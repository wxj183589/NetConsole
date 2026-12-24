// @vitest-environment happy-dom

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ElMessage, ElMessageBox } from 'element-plus'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '../../api/siteStorage'
import * as tasks from '../../api/tasks'
import * as integer from '../../api/v2IntegerCatalog'
import { ApiRequestError } from '../../api/client'
import { clearSiteContext, markSiteContextSwitching, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import { setAppLocale } from '../../i18n/runtime'
import type { SiteRecord, SiteRetentionReport } from '../../api/siteStorage'
import SiteStoragePanel from './SiteStoragePanel.vue'

vi.mock('../../api/siteStorage')
vi.mock('../../api/tasks')
vi.mock('../../api/v2IntegerCatalog')

const workspace = vi.hoisted(() => ({
  checkpoint: {
    schemaVersion: 1 as const,
    windowId: 'main',
    activeTabId: 'mesh-tab',
    tabs: [],
  },
  createSnapshot: vi.fn(),
  prepareForSiteSwitch: vi.fn(),
  restoreAfterFailedSiteSwitch: vi.fn(),
}))
vi.mock('../../stores/workspace', () => ({ useWorkspaceStore: () => workspace }))

const adapter = {
  hostType: 'electron' as const,
  selectDataRootDirectory: vi.fn(async () => ({ cancelled: true })),
  writeClipboardText: vi.fn(async (_text:string) => ({ success:true })),
  selectSitePackage: vi.fn(async () => ({ cancelled: true })),
  selectSiteExportDestination: vi.fn(async () => ({ cancelled: true })),
  restartBackend: vi.fn(async (): Promise<{ success: boolean; error?: string }> => ({ success: true })),
  restartApplication: vi.fn(async (): Promise<{ success: boolean; error?: string }> => ({ success: true })),
  openTaskWindow: vi.fn(async () => ({ success: true })),
  executeSettingsAction: vi.fn(async () => ({ success: true })),
  refreshSiteContext: vi.fn(async () => undefined),
  onTraySiteSwitchRequested: vi.fn(() => () => undefined),
  reportSiteSwitchState: vi.fn(),
}
const runtimeConfig = vi.fn()
let runtimeListener: (status: { state: string }) => void
let runtimeState = 'ready'
function emitRuntimeState(state: string) { runtimeState = state; runtimeListener({ state }) }
vi.mock('../../platform/runtime', () => ({
  getPlatformAdapter: () => adapter,
  getRuntimeConfig: () => runtimeConfig(),
  getPlatformRuntimeStatus: () => ({ state: runtimeState }),
  onPlatformRuntimeStatusChanged: (listener: typeof runtimeListener) => { runtimeListener = listener; return () => undefined },
}))

const mountedPanels: VueWrapper[] = []

function mountPanel(options: Record<string, unknown> = {}) {
  const wrapper = mount(SiteStoragePanel, options as never)
  mountedPanels.push(wrapper)
  return wrapper
}

function site(overrides: Partial<SiteRecord> = {}): SiteRecord {
  return {
    site_id: 'demo',
    display_name: '演示局点',
    line_name: null,
    project_type: null,
    created_at: '',
    updated_at: '',
    remark: '',
    active: true,
    size_bytes: 1024,
    site_kind: 'demo',
    classification: 'managed_demo',
    managed_demo: true,
    demo_seed_version: '2026.07.21.1',
    migration_status: 'current',
    data_integrity: 'ok',
    recommended_action: 'keep_and_review',
    audited_at: '2026-07-21T08:00:00+08:00',
    ...overrides,
  }
}

function retentionReport(overrides: Partial<SiteRetentionReport> = {}): SiteRetentionReport {
  return {
    scan_token: 'a'.repeat(64),
    site_id: 'demo',
    display_name: '演示局点',
    generated_at: '2026-08-13T12:00:00+00:00',
    policy: {
      backup_archive_days: 30,
      backup_delete_days: 90,
      online_mr_raw_archive_days: 30,
      task_event_retention_days: 90,
      task_retention_status: 'USER_POLICY_REQUIRED',
      typed_task_retention_apply_enabled: false,
      typed_task_retention_proposal: {
        progress_event_days: 14,
        ordinary_event_days: 30,
        terminal_metadata_days: 90,
        terminal_snapshot_days: 90,
        terminal_result_days: 90,
      },
      rollback_keep_count: 2,
    },
    summary: {
      total_bytes: 8 * 1024 ** 3,
      current_database_bytes: 1024 ** 3,
      raw_bytes: 2 * 1024 ** 3,
      parsed_bytes: 1024 ** 3,
      backup_bytes: 4 * 1024 ** 3,
      other_bytes: 0,
      safe_cleanup_bytes: 700 * 1024 ** 2,
      compressible_bytes: 200 * 1024 ** 2,
      actionable_count: 2,
    },
    candidates: [
      {
        candidate_id: 'safe-delete',
        category: 'outdated_database',
        relative_path: 'files/backups/database-migrations/devices-before-old.sqlite',
        display_name: 'devices-before-old.sqlite',
        size_bytes: 700 * 1024 ** 2,
        estimated_release_bytes: 700 * 1024 ** 2,
        age_days: 100,
        status: 'historical_migration_version',
        recommended_action: 'delete',
        safe: true,
        reason: '当前 schema 更高且存在更新回滚副本',
        details: { schema_version: '2026.07.01.old' },
      },
      {
        candidate_id: 'safe-archive',
        category: 'expired_raw',
        relative_path: 'files/rail_transit/online_mr/MR-01/sessions/session-1/raw',
        display_name: 'Online MR session-1 原始数据',
        size_bytes: 300 * 1024 ** 2,
        estimated_release_bytes: 200 * 1024 ** 2,
        age_days: 45,
        status: 'archived_raw_copy',
        recommended_action: 'archive',
        safe: true,
        reason: '完整会话包已校验',
        details: { session_id: 'session-1' },
      },
      {
        candidate_id: 'unknown',
        category: 'outdated_database',
        relative_path: 'files/backups/unknown.sqlite',
        display_name: 'unknown.sqlite',
        size_bytes: 64 * 1024 ** 2,
        estimated_release_bytes: 0,
        age_days: 200,
        status: 'unknown_database',
        recommended_action: 'keep',
        safe: false,
        reason: '数据库类型或 schema 无法确认，只能人工复核',
        details: {},
      },
    ],
    ...overrides,
  }
}

async function emitSiteCommand(wrapper: VueWrapper, siteId: string, command: string): Promise<void> {
  const dropdown = wrapper.findAllComponents({ name: 'ElDropdown' })
    .find((item) => item.find(`[data-testid="more-site-${siteId}"]`).exists())
  expect(dropdown).toBeDefined()
  dropdown!.vm.$emit('command', command)
  await flushPromises()
}

beforeEach(async () => {
  vi.clearAllMocks()
  const actual=await vi.importActual<typeof import('../../api/v2IntegerCatalog')>('../../api/v2IntegerCatalog')
  vi.mocked(integer.validStoppedCopyVerification).mockImplementation(actual.validStoppedCopyVerification)
  setSiteContextMode('legacy')
  clearSiteContext()
  runtimeState = 'ready'
  runtimeConfig.mockReturnValue({ hostType: 'electron' })
  workspace.createSnapshot.mockReturnValue(workspace.checkpoint)
  workspace.prepareForSiteSwitch.mockResolvedValue(workspace.checkpoint)
  workspace.restoreAfterFailedSiteSwitch.mockResolvedValue(undefined)
  vi.mocked(api.listSites).mockResolvedValue([site()])
  vi.mocked(api.getActiveSite).mockResolvedValue(site())
  vi.mocked(api.getDataRoot).mockResolvedValue({ data_root: 'C:\\data', default_data_root: 'C:\\default', site_count: 1, active_site_id: 'demo', storage_mode: 'persistent', data_root_kind: 'persistent', persistent: true })
  vi.mocked(api.preflightSiteActivation).mockResolvedValue({ ready: true, target_site_id: 'line-12', previous_site_id: 'demo' })
})

afterEach(() => {
  mountedPanels.splice(0).forEach((wrapper) => wrapper.unmount())
  setAppLocale('zh_CN')
  vi.restoreAllMocks()
})

describe('SiteStoragePanel', () => {
  it('shows the active site and controlled storage actions', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    expect(wrapper.text()).toContain('演示局点')
    expect(wrapper.text()).toContain('全局数据根')
    expect(wrapper.find('[data-testid="create-site"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="import-site"]').text()).toBe('导入数据包')
    expect(wrapper.find('[data-testid="export-site"]').text()).toContain('导出当前局点')
    expect(wrapper.find('[data-testid="migrate-data-root"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('线路未填写')
    expect(wrapper.text()).toContain('项目类型未填写')
  })

  it('exports only selected sites with column preferences after confirmation', async () => {
    vi.mocked(api.listSites).mockResolvedValueOnce([
      site(), site({ site_id: 'line-12', display_name: '十二号线', active: false }),
    ])
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    adapter.selectSiteExportDestination.mockResolvedValueOnce({ cancelled: false, path: 'C:\\exports\\bundle.zip' } as never)
    vi.mocked(api.exportLightweightBundle).mockResolvedValueOnce({ task_id: 'bundle-task', task_type: 'site_batch_lightweight_export' })
    const wrapper = mountPanel()
    await flushPromises()

    const checkbox = wrapper.find('[aria-label="选择局点 演示局点"]')
    expect(checkbox.exists()).toBe(true)
    await checkbox.find('input').setValue(true)
    await wrapper.get('[data-testid="export-sites-batch"]').trigger('click')
    await flushPromises()

    expect(ElMessageBox.confirm).toHaveBeenCalledWith(
      expect.stringContaining('设备账号、密码和连接参数会随包迁移'), expect.any(String), expect.any(Object),
    )
    expect(api.exportLightweightBundle).toHaveBeenCalledWith(
      ['demo'], 'C:\\exports\\bundle.zip', expect.any(Object),
    )
    expect(adapter.openTaskWindow).toHaveBeenCalled()
  })

  it('localizes the batch lightweight export confirmation in English', async () => {
    setAppLocale('en_US')
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    adapter.selectSiteExportDestination.mockResolvedValueOnce({ cancelled: true } as never)
    const wrapper = mountPanel()
    await flushPromises()

    const checkbox = wrapper.find('[aria-label="Select site 演示局点"]')
    await checkbox.find('input').setValue(true)
    expect(wrapper.get('[data-testid="export-sites-batch"]').text()).toContain('Export lightweight packages (1)')
    await wrapper.get('[data-testid="export-sites-batch"]').trigger('click')
    await flushPromises()

    expect(ElMessageBox.confirm).toHaveBeenCalledWith(
      expect.stringContaining('Device accounts, passwords, and connection parameters are included'),
      'Confirm batch export',
      expect.objectContaining({ confirmButtonText: 'Continue export', cancelButtonText: 'Cancel' }),
    )
  })

  it('localizes lightweight import column preference feedback in English', async () => {
    setAppLocale('en_US')
    const warning = vi.spyOn(ElMessage, 'warning')
    const success = vi.spyOn(ElMessage, 'success')
    const wrapper = mountPanel()
    await flushPromises()
    const restoreImportedTablePreferences = (wrapper.vm as unknown as {
      restoreImportedTablePreferences: (preferences: Record<string, unknown>) => Promise<void>
    }).restoreImportedTablePreferences

    await restoreImportedTablePreferences({
      'netconsole.table-preferences.v2:demo': { version: 1, order: ['site'], columns: [{ key: 'site', visible: true }] },
    })
    expect(success).toHaveBeenCalledWith('Restored 1 table column settings.')

    await restoreImportedTablePreferences({ invalid: {} })
    expect(warning).toHaveBeenCalledWith('The site data was imported, but 1 table settings could not be restored.')
  })

  it('freezes the central site context across Save As and cancels a stale export', async () => {
    setActiveSiteContext({ site_id: 'site-b', display_name: '十二号线', revision: 'rev-b' })
    let finishSaveAs: ((value: { cancelled: boolean; path?: string }) => void) | undefined
    adapter.selectSiteExportDestination.mockReturnValueOnce(new Promise((resolve) => {
      finishSaveAs = resolve
    }) as never)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    const warning = vi.spyOn(ElMessage, 'warning')
    const wrapper = mountPanel()
    await flushPromises()

    const dropdown = wrapper.findComponent({ name: 'ElDropdown' })
    dropdown.vm.$emit('command', 'lightweight')
    await vi.waitFor(() => expect(adapter.selectSiteExportDestination).toHaveBeenCalledWith(
      expect.stringContaining('十二号线_轻量包_'),
    ))

    setActiveSiteContext({ site_id: 'site-c', display_name: '十三号线', revision: 'rev-c' })
    markSiteContextSwitching()
    finishSaveAs?.({ cancelled: false, path: 'C:\\exports\\stale.zip' })
    await flushPromises()

    expect(api.exportSite).not.toHaveBeenCalled()
    expect(warning).toHaveBeenCalledWith('局点已发生变化，已取消本次导出，请重新导出当前局点')
  })

  it('does not submit an export task when the native Save As dialog is cancelled', async () => {
    setActiveSiteContext({ site_id: 'demo', display_name: '演示局点', revision: 'rev-demo' })
    adapter.selectSiteExportDestination.mockResolvedValueOnce({ cancelled: true } as never)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    const wrapper = mountPanel()
    await flushPromises()

    wrapper.findComponent({ name: 'ElDropdown' }).vm.$emit('command', 'lightweight')
    await flushPromises()

    expect(api.exportSite).not.toHaveBeenCalled()
    expect(adapter.openTaskWindow).not.toHaveBeenCalled()
  })

  it('refreshes the settings list after another surface commits a site context', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    vi.mocked(api.listSites).mockResolvedValue([site({ site_id: 'line-12', display_name: '十二号线', active: true })])
    window.dispatchEvent(new CustomEvent('netconsole:site-context-changed', {
      detail: { siteId: 'line-12', displayName: '十二号线', revision: 'rev-12' },
    }))
    await flushPromises()

    expect(api.listSites).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('十二号线')
  })

  it('exposes a confirmed software restart action for desktop runtime recovery', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="restart-application"]').trigger('click')
    await flushPromises()

    expect(adapter.restartApplication).toHaveBeenCalledOnce()
  })

  it('shows real site information and treats blank legacy fields as missing', async () => {
    vi.mocked(api.listSites).mockResolvedValue([
      site({ site_id: 'line-filled', display_name: '已填写局点', active: false, site_kind: 'formal', line_name: '杭州地铁10号线', project_type: 'PIS车地无线系统' }),
      site({ site_id: 'line-blank', display_name: '空字段局点', active: false, site_kind: 'legacy', line_name: '   ', project_type: '' }),
      site({ site_id: 'line-old', display_name: '旧版局点', active: false, site_kind: 'legacy', line_name: undefined, project_type: undefined }),
    ])

    const wrapper = mountPanel()
    await flushPromises()

    expect(wrapper.text()).toContain('线路：杭州地铁10号线')
    expect(wrapper.text()).toContain('项目类型：PIS车地无线系统')
    expect(wrapper.text()).toContain('空字段局点')
    expect(wrapper.text()).toContain('旧版局点')
    expect(wrapper.text().match(/线路未填写/g)?.length).toBe(2)
    expect(wrapper.text().match(/项目类型未填写/g)?.length).toBe(2)
  })

  it('edits site information, reloads the list and refreshes current site surfaces', async () => {
    const initial = site({ line_name: null, project_type: 'PIS车地无线系统' })
    const updated = site({ display_name: '新演示局点', line_name: '演示线路', project_type: 'PIS车地无线系统' })
    vi.mocked(api.listSites).mockResolvedValueOnce([initial]).mockResolvedValueOnce([updated])
    vi.mocked(api.updateSite).mockResolvedValue(updated)
    const wrapper = mountPanel()
    await flushPromises()

    await emitSiteCommand(wrapper, 'demo', 'edit')
    const dialog = wrapper.findComponent({ name: 'ElDialog' })
    await dialog.get('[data-testid="site-display-name-input"]').setValue(' 新演示局点 ')
    await dialog.get('[data-testid="site-line-name-input"]').setValue(' 演示线路 ')
    await dialog.get('[data-testid="save-site-info"]').trigger('click')
    await flushPromises()

    expect(api.updateSite).toHaveBeenCalledWith('demo', {
      display_name: '新演示局点',
      line_name: '演示线路',
      project_type: 'PIS车地无线系统',
    })
    expect(wrapper.text()).toContain('线路：演示线路')
    expect(adapter.refreshSiteContext).toHaveBeenCalledOnce()
  })

  it('keeps the editor open and shows a duplicate-name backend error', async () => {
    vi.mocked(api.updateSite).mockRejectedValue(new ApiRequestError('局点名称已存在', 409, 'SITE_NAME_CONFLICT'))
    const message = vi.spyOn(ElMessage, 'error')
    const wrapper = mountPanel()
    await flushPromises()

    await emitSiteCommand(wrapper, 'demo', 'rename')
    const dialog = wrapper.findComponent({ name: 'ElDialog' })
    await dialog.get('[data-testid="site-display-name-input"]').setValue('重复局点')
    await dialog.get('[data-testid="save-site-info"]').trigger('click')
    await flushPromises()

    expect(message).toHaveBeenCalledWith('局点名称已存在')
    expect(api.listSites).toHaveBeenCalledOnce()
    expect(dialog.props('modelValue')).toBe(true)
  })

  it('applies a successful data-root refresh when the site list request fails', async () => {
    vi.mocked(api.listSites).mockRejectedValueOnce(new Error('site list unavailable'))
    vi.mocked(api.getDataRoot).mockResolvedValueOnce({ data_root: 'D:\\partial-data', default_data_root: 'C:\\default', site_count: 1, active_site_id: 'demo', storage_mode: 'persistent', data_root_kind: 'persistent', persistent: true })

    const wrapper = mountPanel()
    await flushPromises()

    expect(wrapper.text()).toContain('D:\\partial-data')
    expect(wrapper.text()).toContain('部分数据刷新失败，已保留最后成功数据')
    expect(wrapper.text()).toContain('局点列表（site list unavailable）')
  })

  it('inspects a selected data package before opening the merge dialog', async () => {
    adapter.selectSitePackage.mockResolvedValueOnce({ cancelled: false, path: 'C:\\packages\\line.ncresult' } as never)
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      site_id: 'demo',
      target_site_id: 'demo',
      site_uuid: 'site-1',
      site_name: '演示局点',
      package_type: 'collection_return',
      package_id: 'package-1',
      base_revision: 35,
      local_revision: 42,
      file_count: 3,
      site_identity_match: true,
      new_files: 2,
      duplicate_files: 1,
      new_tasks: 1,
      updated_tasks: 0,
      new_records: 0,
      updated_records: 1,
      duplicate_records: 0,
      unsupported_records: 0,
      deletion_requests: 0,
      conflict_count: 0,
      conflicts: [],
      invalid_count: 0,
      estimated_additional_bytes: 1024,
      create_snapshot: true,
      can_import: true,
      contains_credentials: false,
      credentials_encrypted: false,
      encrypted: false,
      credential_reentry_count: 0,
    })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-testid="import-site"]').trigger('click')
    await flushPromises()

    expect(api.inspectSitePackage).toHaveBeenCalledWith('C:\\packages\\line.ncresult')
    expect(api.importSite).not.toHaveBeenCalled()
  })

  it('inspects a plain full package without requesting a migration password', async () => {
    const passwordPrompt = vi.spyOn(ElMessageBox, 'prompt')
    adapter.selectSitePackage.mockResolvedValueOnce({ cancelled: false, path: 'C:\\packages\\full.ncsite' } as never)
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      site_id: 'demo',
      site_uuid: 'site-1',
      site_name: '演示局点',
      package_type: 'full_migration',
      package_id: 'package-1',
      base_revision: 1,
      file_count: 4,
      conflict_count: 0,
      conflicts: [],
      invalid_count: 0,
      estimated_additional_bytes: 4096,
      can_import: true,
      contains_credentials: true,
      credentials_encrypted: false,
      encrypted: false,
      credential_reentry_count: 0,
    })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="import-site"]').trigger('click')
    await flushPromises()

    expect(passwordPrompt).not.toHaveBeenCalled()
    expect(api.inspectSitePackage).toHaveBeenCalledOnce()
    expect(api.inspectSitePackage).toHaveBeenCalledWith('C:\\packages\\full.ncsite')
    expect(wrapper.text()).toContain('完整迁移包包含设备用户名和密码，请妥善保管')
  })

  it('previews a lightweight package through the same import dialog', async () => {
    adapter.selectSitePackage.mockResolvedValueOnce({ cancelled: false, path: 'C:\\packages\\lightweight.zip' } as never)
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      site_id: 'demo',
      site_uuid: 'site-1',
      site_name: '演示局点',
      package_type: 'lightweight',
      package_profile: 'lightweight',
      package_id: 'package-lightweight',
      base_revision: 1,
      file_count: 8,
      conflict_count: 0,
      conflicts: [],
      invalid_count: 0,
      estimated_additional_bytes: 4096,
      can_import: true,
      contains_credentials: true,
      credentials_encrypted: false,
      encrypted: false,
      credential_reentry_count: 0,
    })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="import-site"]').trigger('click')
    await flushPromises()

    expect(api.inspectSitePackage).toHaveBeenCalledWith('C:\\packages\\lightweight.zip')
    expect(wrapper.text()).toContain('轻量包包含设备账号、密码及连接参数')
    expect(wrapper.get('[data-testid="lightweight-merge-contract"]').text()).toContain('未随包携带的本地记录会保留')
  })

  it('binds lightweight engineering previews and confirmation to the current target', async () => {
    const path = '/isolated/lightweight.zip'
    const source: api.SitePackageInspection = {
      site_id: 'source', site_uuid: 'stable-site', site_name: '来源',
      package_type: 'lightweight', package_profile: 'lightweight', package_id: 'package-lightweight',
      base_revision: 1, file_count: 8, conflict_count: 0, conflicts: [], invalid_count: 0,
      estimated_additional_bytes: 4096, can_import: true, contains_credentials: false,
      credentials_encrypted: false, encrypted: false, credential_reentry_count: 0,
      ap_design_engineering: { schema_version: 3, counts: {} },
    }
    const reason = '同一稳定设备 UUID 在两端的本地编号不同，已阻止覆盖或自动换号'
    const merge = { inserts: 1, updates: 0, conflicts: [], unmatched_ap_refs: [], publications: [], preview_token: 'alpha-token' }
    const alpha = { ...source, engineering_merge: merge }
    const beta = { ...source, can_import: false, engineering_conflict_reason: reason,
      engineering_merge: { ...merge, conflicts: [reason], preview_token: 'beta-token',
        device_conflict_counts: { DEVICE_STABLE_UUID_DIFFERENT_LOCAL_ID: 1 } } }
    let finishAlpha!: (response: api.SitePackageInspection) => void
    let accept!: () => void
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockImplementationOnce(() => new Promise(resolve => { accept = () => resolve('confirm' as never) }))
    vi.mocked(api.inspectSitePackage).mockResolvedValueOnce(source)
      .mockImplementationOnce(() => new Promise(resolve => { finishAlpha = resolve }))
      .mockResolvedValueOnce(beta).mockResolvedValue(alpha)
    vi.mocked(api.listSites).mockResolvedValue([
      site({site_id:'alpha', display_name:'接收甲'}), site({site_id:'beta', display_name:'接收乙', active:false}),
    ])
    adapter.selectSitePackage.mockResolvedValueOnce({ cancelled: false, path } as never)
    const wrapper = mountPanel()
    const submit = () => wrapper.get('[data-testid="package-import-submit"]')
    const select = async (label: string) => {
      await wrapper.get('[data-testid="package-merge-target"] .el-select__wrapper').trigger('click')
      await flushPromises()
      const option = wrapper.findAll('.el-select-dropdown__item').find(item => item.text() === label)
      expect(option).toBeDefined()
      await option!.trigger('click')
      await flushPromises()
    }
    await flushPromises()
    await wrapper.get('[data-testid="import-site"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="package-replace-mode"] input').setValue(true)
    expect(submit().text()).toBe('预览工程变更')
    await submit().trigger('click')
    expect(api.inspectSitePackage).toHaveBeenLastCalledWith(path, 'alpha')
    await select('接收乙')
    expect(submit().text()).toBe('预览工程变更')
    await submit().trigger('click')
    await flushPromises()
    expect(api.inspectSitePackage).toHaveBeenLastCalledWith(path, 'beta')
    expect(wrapper.text()).toContain(reason)
    expect(submit().attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="lightweight-merge-blocked"]').text()).toContain('本次不会新增、更新或删除任何记录')
    expect(wrapper.text()).toContain('1 候选新增')
    finishAlpha(alpha)
    await flushPromises()
    expect(wrapper.text()).toContain(reason)
    expect(submit().attributes('disabled')).toBeDefined()
    expect(api.importSite).not.toHaveBeenCalled()
    await select('接收甲')
    expect(wrapper.text()).not.toContain(reason)
    expect(submit().text()).toBe('预览工程变更')
    await submit().trigger('click')
    await flushPromises()
    expect(submit().text()).toBe('确认合并…')
    expect(confirm).not.toHaveBeenCalled()
    await submit().trigger('click')
    await flushPromises()
    expect(confirm).toHaveBeenCalledOnce()
    await select('接收乙')
    accept()
    await flushPromises()
    expect(submit().text()).toBe('预览工程变更')
    expect(api.importSite).not.toHaveBeenCalled()
  })

  it('describes portable credentials in the unified lightweight package', async () => {
    const passwordPrompt = vi.spyOn(ElMessageBox, 'prompt')
    adapter.selectSitePackage.mockResolvedValueOnce({ cancelled: false, path: 'C:\\packages\\lightweight.zip' } as never)
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      site_id: 'demo', site_uuid: 'site-1', site_name: '演示局点',
      package_type: 'lightweight', package_profile: 'lightweight', package_id: 'package-lightweight',
      base_revision: 1, file_count: 8, conflict_count: 0, conflicts: [], invalid_count: 0,
      estimated_additional_bytes: 4096, can_import: true, contains_credentials: true,
      credentials_encrypted: false, encrypted: false, credential_reentry_count: 0,
      ap_design_engineering: { schema_version: 3, counts: { devices: 1, rail_ap_design_version: 1, rail_infra_node: 1, rail_ap_design_point_identity: 1, rail_ap_design_association: 1 } },
    } as never)
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="import-site"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('轻量包包含设备账号、密码及连接参数')
    expect(passwordPrompt).not.toHaveBeenCalled()
  })

  it('exposes one stable focus target and applies only a visual focus state', async () => {
    const scrollIntoView = vi.spyOn(HTMLElement.prototype, 'scrollIntoView').mockImplementation(() => undefined)
    const focus = vi.spyOn(HTMLElement.prototype, 'focus').mockImplementation(() => undefined)
    const wrapper = mountPanel({ props: { focused: true } })
    await flushPromises()

    expect(wrapper.get('#site-storage-management').classes()).toContain('storage-panel--focused')
    await (wrapper.vm as unknown as { focus(): Promise<void> }).focus()
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
    expect(focus).toHaveBeenCalledWith({ preventScroll: true })
    expect(api.activateSite).not.toHaveBeenCalled()
    expect(adapter.restartBackend).not.toHaveBeenCalled()
  })

  it('renders every legacy site returned by the registry API', async () => {
    vi.mocked(api.listSites).mockResolvedValue([
      site(),
      site({ site_id: 'legacy-dfd356e96ea0', display_name: '宁波地铁12号线', active: false, size_bytes: 2048, site_kind: 'legacy', classification: 'legacy_valid', managed_demo: false, demo_seed_version: '', migration_status: 'pending', data_integrity: 'unknown', recommended_action: 'audit_required' }),
    ])
    vi.mocked(api.getDataRoot).mockResolvedValue({ data_root: 'C:\\data', default_data_root: 'C:\\default', site_count: 2, active_site_id: 'demo', storage_mode: 'persistent', data_root_kind: 'persistent', persistent: true })

    const wrapper = mountPanel()
    await flushPromises()

    expect(wrapper.text()).toContain('宁波地铁12号线')
    expect(wrapper.text()).toContain('legacy-dfd356e96ea0')
    expect(wrapper.text()).toContain('2 个局点')
  })

  it('shows concrete blocking tasks and opens the selected task in Task Center', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    vi.mocked(api.listSites).mockResolvedValue([
      site(),
      site({ site_id: 'line-12', display_name: '十二号线', active: false, site_kind: 'formal', classification: 'normal_site', managed_demo: false }),
    ])
    vi.mocked(api.activateSite).mockRejectedValueOnce(new ApiRequestError(
      '存在仍在运行的任务，无法切换局点',
      409,
      'SITE_HAS_ACTIVE_TASKS',
      { blocking_tasks: [{ task_id: 'task-1', task_type: 'device_collect', task_name: '设备采集', status: 'RUNNING', blocking_reason: '任务宿主仍在运行' }] },
    ))
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="switch-site-line-12"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="site-blocking-tasks"]').text()).toContain('设备采集')
    expect(wrapper.get('[data-testid="site-blocking-tasks"]').text()).toContain('RUNNING')
    expect(wrapper.get('[data-testid="site-blocking-tasks"]').text()).toContain('task-1')
    await wrapper.get('[data-testid="site-blocking-tasks"] button').trigger('click')
    expect(adapter.openTaskWindow).toHaveBeenCalledWith({ taskId: 'task-1', module: 'logs' })
  })

  it('releases the switch button after Backend restart failure', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    vi.mocked(api.listSites).mockResolvedValue([
      site(),
      site({ site_id: 'line-12', display_name: '十二号线', active: false, site_kind: 'formal', classification: 'normal_site', managed_demo: false }),
    ])
    vi.mocked(api.activateSite).mockResolvedValueOnce(site({ site_id: 'line-12', active: true }) as never)
    adapter.restartBackend.mockResolvedValueOnce({ success: false, error: 'Backend 重启失败，已恢复原局点。' })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="switch-site-line-12"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Backend 重启失败，已恢复原局点。')
    expect(wrapper.get('[data-testid="switch-site-line-12"]').attributes('disabled')).toBeUndefined()
    expect(workspace.restoreAfterFailedSiteSwitch).toHaveBeenCalledWith(workspace.checkpoint)
  })

  it('enters the metadata workspace before preflight and reports success only after Backend ready', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    vi.mocked(api.listSites).mockResolvedValue([
      site(),
      site({ site_id: 'line-12', display_name: '十二号线', active: false, site_kind: 'formal', classification: 'normal_site', managed_demo: false }),
    ])
    vi.mocked(api.activateSite).mockResolvedValueOnce({ site_id: 'line-12', restart_required: true })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="switch-site-line-12"]').trigger('click')
    await flushPromises()

    expect(workspace.prepareForSiteSwitch).toHaveBeenCalledWith(
      'line-12',
      expect.stringMatching(/^\/storage-management\?section=site-storage&site_focus=site-switch-/),
    )
    expect(api.preflightSiteActivation).toHaveBeenCalledWith('line-12')
    expect(api.activateSite).toHaveBeenCalledWith('line-12')
    expect(adapter.restartBackend).toHaveBeenCalledWith({ activeSiteId: 'line-12' })
    expect(workspace.prepareForSiteSwitch.mock.invocationCallOrder[0])
      .toBeLessThan(vi.mocked(api.preflightSiteActivation).mock.invocationCallOrder[0])
    expect(vi.mocked(api.preflightSiteActivation).mock.invocationCallOrder[0])
      .toBeLessThan(vi.mocked(api.activateSite).mock.invocationCallOrder[0])
    expect(vi.mocked(api.activateSite).mock.invocationCallOrder[0])
      .toBeLessThan(adapter.restartBackend.mock.invocationCallOrder[0])
    expect(workspace.restoreAfterFailedSiteSwitch).not.toHaveBeenCalled()
  })

  it('blocks a site switch while system settings have unsaved changes', async () => {
    vi.mocked(api.listSites).mockResolvedValue([
      site(),
      site({ site_id: 'line-12', display_name: '十二号线', active: false, site_kind: 'formal', classification: 'normal_site', managed_demo: false }),
    ])
    const wrapper = mountPanel({ props: { switchBlocked: true } })
    await flushPromises()

    await wrapper.get('[data-testid="switch-site-line-12"]').trigger('click')
    await flushPromises()

    expect(api.activateSite).not.toHaveBeenCalled()
    expect(workspace.prepareForSiteSwitch).not.toHaveBeenCalled()
  })

  it('creates a site only after collecting display name and stable id', async () => {
    vi.spyOn(ElMessageBox, 'prompt')
      .mockResolvedValueOnce({ value: '宁波地铁12号线' } as never)
      .mockResolvedValueOnce({ value: 'ningbo-line-12' } as never)
    vi.mocked(api.createSite).mockResolvedValue(site({ site_id: 'ningbo-line-12', display_name: '宁波地铁12号线', active: false, size_bytes: 0, site_kind: 'formal', classification: 'normal_site', managed_demo: false, demo_seed_version: '' }))
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-testid="create-site"]').trigger('click')
    await flushPromises()

    expect(api.createSite).toHaveBeenCalledWith({ site_id: 'ningbo-line-12', display_name: '宁波地铁12号线' })
  })

  it('makes isolated test storage visibly read-only', async () => {
    vi.mocked(api.getDataRoot).mockResolvedValue({
      data_root: '<temporary>',
      default_data_root: '<unavailable>',
      site_count: 1,
      active_site_id: 'demo',
      storage_mode: 'isolated_test',
      data_root_kind: 'temporary',
      persistent: false,
    })

    const wrapper = mountPanel()
    await flushPromises()

    expect(wrapper.find('[data-testid="isolated-storage-alert"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('临时测试数据根')
    expect(wrapper.find('[data-testid="create-site"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="migrate-data-root"]').exists()).toBe(false)
  })

  it('runs the site audit as a task and refreshes the lifecycle summary', async () => {
    vi.mocked(api.auditSite).mockResolvedValue({ task_id: 'audit-1', task_type: 'site_audit' })
    vi.mocked(tasks.getTask).mockResolvedValue({ status: 'COMPLETED' } as never)
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-testid="audit-site-demo"]').trigger('click')
    await flushPromises()

    expect(api.auditSite).toHaveBeenCalledWith('demo')
    expect(adapter.openTaskWindow).toHaveBeenCalledWith({ taskId: 'audit-1', module: 'logs' })
    expect(api.listSites).toHaveBeenCalledTimes(2)
  })

  it('submits the first retention scan and renders all cleanup sections', async () => {
    vi.mocked(api.getLatestSiteRetention)
      .mockRejectedValueOnce(new ApiRequestError('尚未生成数据清理扫描', 404, 'SITE_RETENTION_SCAN_NOT_FOUND'))
      .mockResolvedValueOnce(retentionReport())
    vi.mocked(api.scanSiteRetention).mockResolvedValue({ task_id: 'scan-1', task_type: 'site_retention_scan' })
    vi.mocked(tasks.getTask).mockResolvedValue({ status: 'COMPLETED' } as never)
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="retention-site-demo"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('尚未生成数据清理扫描')

    await wrapper.get('[data-testid="retention-scan"]').trigger('click')
    await flushPromises()

    expect(api.scanSiteRetention).toHaveBeenCalledWith('demo')
    expect(adapter.openTaskWindow).toHaveBeenCalledWith({ taskId: 'scan-1', module: 'logs' })
    expect(wrapper.get('[data-testid="retention-summary"]').text()).toContain('8.0 GB')
    expect(wrapper.text()).toContain('过期原始包/日志')
    expect(wrapper.text()).toContain('历史数据库备份')
    expect(wrapper.text()).toContain('过时数据库版本')
    expect(wrapper.text()).toContain('数据库历史记录/空间压缩')
  })

  it('keeps unknown databases disabled and executes only explicitly selected safe items', async () => {
    vi.mocked(api.getLatestSiteRetention)
      .mockResolvedValueOnce(retentionReport())
      .mockResolvedValueOnce(retentionReport({ candidates: [], summary: { ...retentionReport().summary, safe_cleanup_bytes: 0, compressible_bytes: 0, actionable_count: 0 } }))
    vi.mocked(api.applySiteRetention).mockResolvedValue({ task_id: 'apply-1', task_type: 'site_retention_apply' })
    vi.mocked(api.scanSiteRetention).mockResolvedValue({ task_id: 'scan-2', task_type: 'site_retention_scan' })
    vi.mocked(tasks.getTask).mockResolvedValue({ status: 'COMPLETED' } as never)
    const prompt = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValue({ value: '演示局点', action: 'confirm' } as never)
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="retention-site-demo"]').trigger('click')
    await flushPromises()
    const unknown = wrapper.getComponent(
      '[data-testid="retention-candidate-unknown"]',
    ) as VueWrapper
    expect((unknown.props() as Record<string, unknown>).disabled).toBe(true)
    unknown.vm.$emit('change', true)
    const safeDelete = wrapper.getComponent(
      '[data-testid="retention-candidate-safe-delete"]',
    ) as VueWrapper
    safeDelete.vm.$emit('change', true)
    await flushPromises()

    expect(wrapper.text()).toContain('已选 1 项')
    await wrapper.get('[data-testid="retention-execute"]').trigger('click')
    await flushPromises()

    expect(prompt).toHaveBeenCalledWith(
      expect.stringContaining('预计释放 700.0 MB'),
      '确认执行数据清理',
      expect.objectContaining({ inputPlaceholder: '演示局点' }),
    )
    expect(api.applySiteRetention).toHaveBeenCalledWith('demo', 'a'.repeat(64), ['safe-delete'])
    expect(adapter.openTaskWindow).toHaveBeenCalledWith({ taskId: 'apply-1', module: 'logs' })
    expect(api.scanSiteRetention).toHaveBeenCalledWith('demo')
    expect(wrapper.text()).toContain('可处理 0 项')
  })

  it('shows only safe audit facts and does not render server paths', async () => {
    const alert = vi.spyOn(ElMessageBox, 'alert').mockResolvedValue(undefined as never)
    vi.mocked(api.getLatestSiteAudit).mockResolvedValue({
      display_name: '演示局点', site_id: 'demo', total_size: 1024, file_count: 8, directory_count: 4,
      is_current: false, is_registered: true, is_referenced_by_bootstrap: false, is_demo: true,
      managed_demo: true, demo_seed_version: '2026.07.21.1', migration_status: 'current',
      raw_log_count: 1, parsed_database_count: 2, report_count: 0, artifact_count: 0, task_count: 0,
      online_mr_session_count: 0, mesh_source_count: 1, unique_business_data: false,
      duplicate_candidates: [], referenced_records: [], classification: 'managed_demo',
      recommended_action: 'keep_and_review', can_delete: false, safe_to_replace: true,
      physical_path: 'C:\\private\\sites\\demo', manifest_path: 'C:\\private\\audit.json',
    } as never)
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-testid="show-audit-demo"]').trigger('click')
    await flushPromises()

    const content = String(alert.mock.calls[0]?.[0])
    expect(content).toContain('文件：8 个')
    expect(content).toContain('唯一业务数据：无')
    expect(content).not.toMatch(/[A-Z]:\\/i)
    expect(content).not.toContain('manifest')
  })

  it('applies cleanup only after prepare and explicit confirmation', async () => {
    const emptyShell = site({ site_id: 'legacy-empty', display_name: 'Legacy 空壳', active: false, site_kind: 'legacy', classification: 'empty_shell', managed_demo: false, demo_seed_version: '', data_integrity: 'ok', recommended_action: 'safe_delete_to_recycle' })
    vi.mocked(api.listSites).mockResolvedValue([emptyShell])
    vi.mocked(api.prepareSiteCleanup).mockResolvedValue({ cleanup_token: '1234567890abcdef', site_id: 'legacy-empty', classification: 'empty_shell', blocking_reasons: [], recoverable: true, can_delete: true })
    vi.mocked(api.applySiteCleanup).mockResolvedValue({ task_id: 'cleanup-1', task_type: 'site_cleanup_apply' })
    vi.mocked(tasks.getTask).mockResolvedValue({ status: 'COMPLETED' } as never)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue(undefined as never)
    const wrapper = mountPanel()
    await flushPromises()

    await emitSiteCommand(wrapper, 'legacy-empty', 'cleanup')

    expect(api.prepareSiteCleanup).toHaveBeenCalledWith('legacy-empty')
    expect(api.applySiteCleanup).toHaveBeenCalledWith('legacy-empty', '1234567890abcdef')
    expect(adapter.openTaskWindow).toHaveBeenCalledWith({ taskId: 'cleanup-1', module: 'logs' })
  })

  it('does not apply a cleanup plan blocked by the backend', async () => {
    vi.mocked(api.listSites).mockResolvedValue([site({ site_id: 'legacy-current', active: false, site_kind: 'legacy', classification: 'empty_shell', managed_demo: false })])
    vi.mocked(api.prepareSiteCleanup).mockResolvedValue({ cleanup_token: '1234567890abcdef', site_id: 'legacy-current', classification: 'empty_shell', blocking_reasons: ['当前局点不能清理'], recoverable: true, can_delete: false })
    const wrapper = mountPanel()
    await flushPromises()

    await emitSiteCommand(wrapper, 'legacy-current', 'cleanup')

    expect(api.applySiteCleanup).not.toHaveBeenCalled()
  })

  it('rebuilds a non-active Demo only after confirmation', async () => {
    vi.mocked(api.listSites).mockResolvedValue([site({ active: false })])
    vi.mocked(api.rebuildDemoSite).mockResolvedValue({ task_id: 'demo-1', task_type: 'site_demo_rebuild' })
    vi.mocked(tasks.getTask).mockResolvedValue({ status: 'COMPLETED' } as never)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue(undefined as never)
    const wrapper = mountPanel()
    await flushPromises()

    await emitSiteCommand(wrapper, 'demo', 'rebuild-demo')

    expect(api.rebuildDemoSite).toHaveBeenCalledWith(false)
    expect(adapter.openTaskWindow).toHaveBeenCalledWith({ taskId: 'demo-1', module: 'logs' })
  })

  it('keeps the current Demo out of the ordinary delete flow', async () => {
    const warning = vi.spyOn(ElMessage, 'warning')
    const wrapper = mountPanel()
    await flushPromises()

    await emitSiteCommand(wrapper, 'demo', 'delete')

    expect(api.trashSite).not.toHaveBeenCalled()
    expect(warning).toHaveBeenCalledWith('当前局点不可删除，请先切换到其他局点。')
  })

  it('requires the full display name before moving a normal site to trash', async () => {
    const normal = site({ site_id: 'line-1', display_name: '一号线', active: false, site_kind: 'formal', classification: 'normal_site', managed_demo: false })
    vi.mocked(api.listSites).mockResolvedValueOnce([normal]).mockResolvedValueOnce([])
    vi.mocked(api.trashSite).mockResolvedValue({ site_id: 'line-1', display_name: '一号线', trash_path: '.trash/line-1-20260806', recoverable: true })
    const prompt = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValueOnce({ value: '一号线', action: 'confirm' } as never)
    const wrapper = mountPanel()
    await flushPromises()

    await emitSiteCommand(wrapper, 'line-1', 'delete')

    expect(prompt).toHaveBeenCalledWith(
      expect.stringContaining('一号线'),
      '删除局点',
      expect.objectContaining({ inputPlaceholder: '一号线' }),
    )
    expect(api.trashSite).toHaveBeenCalledWith('line-1', '一号线')
    expect(wrapper.text()).not.toContain('一号线')
    expect(adapter.refreshSiteContext).toHaveBeenCalledOnce()
  })

  it('refreshes the list and tray context only after a submitted import completes', async () => {
    adapter.selectSitePackage.mockResolvedValueOnce({ cancelled: false, path: 'C:\\packages\\line.ncsite' } as never)
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      site_id: 'line-6', site_uuid: 'site-6', site_name: '宁波地铁6号线',
      package_type: 'full_migration', package_id: 'package-6', base_revision: 1,
      file_count: 1, conflict_count: 0, conflicts: [], invalid_count: 0,
      estimated_additional_bytes: 0, can_import: true, contains_credentials: true, credentials_encrypted: false,
      encrypted: false, credential_reentry_count: 0,
    })
    vi.mocked(api.importSite).mockResolvedValue({ task_id: 'import-6', task_type: 'site_import' })
    vi.mocked(tasks.getTask).mockResolvedValueOnce({ status: 'RUNNING' } as never)
      .mockResolvedValueOnce({ status: 'COMPLETED' } as never)
    vi.mocked(api.listSites)
      .mockResolvedValueOnce([site()])
      .mockResolvedValueOnce([site(), site({ site_id: 'line-6', display_name: '宁波地铁6号线', active: false, site_kind: 'formal', classification: 'normal_site', managed_demo: false })])
    vi.mocked(api.getDataRoot)
      .mockResolvedValueOnce({ data_root: 'C:\\data', default_data_root: 'C:\\default', site_count: 1, active_site_id: 'demo', storage_mode: 'persistent', data_root_kind: 'persistent', persistent: true })
      .mockResolvedValueOnce({ data_root: 'C:\\data', default_data_root: 'C:\\default', site_count: 2, active_site_id: 'demo', storage_mode: 'persistent', data_root_kind: 'persistent', persistent: true })
      .mockResolvedValueOnce({ data_root: 'C:\\data', default_data_root: 'C:\\default', site_count: 2, active_site_id: 'line-6', storage_mode: 'persistent', data_root_kind: 'persistent', persistent: true })
    const success = vi.spyOn(ElMessage, 'success')
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="import-site"]').trigger('click')
    await flushPromises()
    const importButton = wrapper.findAll('button').find((button) => button.text().includes('导入并合并'))
    expect(importButton).toBeDefined()
    await importButton!.trigger('click')
    await new Promise((resolve) => setTimeout(resolve, 800))
    await flushPromises()

    expect(api.listSites).toHaveBeenCalledTimes(3)
    expect(api.getDataRoot).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).toContain('宁波地铁6号线')
    expect(wrapper.text()).toContain('2 个局点')
    expect(adapter.refreshSiteContext).toHaveBeenCalledOnce()
    expect(success).toHaveBeenCalledWith('数据包导入任务已提交')
    expect(success).toHaveBeenCalledWith('局点数据包导入完成')
  })

  it('coalesces rapid Tray requests and finishes at the latest site id', async () => {
    let activeSiteId = 'demo'
    const line12 = site({ site_id: 'line-12', display_name: '宁波地铁12号线', active: false, site_kind: 'formal', classification: 'normal_site', managed_demo: false })
    const line10 = site({ site_id: 'line-10', display_name: '宁波地铁10号线', active: false, site_kind: 'formal', classification: 'normal_site', managed_demo: false })
    vi.mocked(api.listSites).mockImplementation(async () => [
      site({ active: activeSiteId === 'demo' }),
      { ...line12, active: activeSiteId === 'line-12' },
      { ...line10, active: activeSiteId === 'line-10' },
    ])
    vi.mocked(api.getActiveSite).mockImplementation(async () => {
      const current = activeSiteId === 'line-12' ? line12 : activeSiteId === 'line-10' ? line10 : site()
      return { ...current, active: true }
    })
    vi.mocked(api.activateSite).mockImplementation(async (siteId) => {
      activeSiteId = siteId
      const current = siteId === 'line-12' ? line12 : line10
      return { ...current, site_id: siteId, active: true, restart_required: false }
    })
    const wrapper = mountPanel()
    await flushPromises()

    const first = (wrapper.vm as unknown as { requestSwitch(siteId: string): Promise<void> }).requestSwitch('line-12')
    const latest = (wrapper.vm as unknown as { requestSwitch(siteId: string): Promise<void> }).requestSwitch('line-10')
    await Promise.all([first, latest])

    expect(vi.mocked(api.activateSite).mock.calls.map(([siteId]) => siteId)).toEqual(['line-12', 'line-10'])
    expect(activeSiteId).toBe('line-10')
  })

  it('does not report import completion or refresh sites when the import task fails', async () => {
    adapter.selectSitePackage.mockResolvedValueOnce({ cancelled: false, path: 'C:\\packages\\broken.ncsite' } as never)
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      site_id: 'line-6', site_uuid: 'site-6', site_name: '宁波地铁6号线',
      package_type: 'full_migration', package_id: 'package-6', base_revision: 1,
      file_count: 1, conflict_count: 0, conflicts: [], invalid_count: 0,
      estimated_additional_bytes: 0, can_import: true, contains_credentials: true, credentials_encrypted: false,
      encrypted: false, credential_reentry_count: 0,
    })
    vi.mocked(api.importSite).mockResolvedValue({ task_id: 'import-6', task_type: 'site_import' })
    vi.mocked(tasks.getTask).mockResolvedValue({ status: 'FAILED' } as never)
    const success = vi.spyOn(ElMessage, 'success')
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="import-site"]').trigger('click')
    await flushPromises()
    const importButton = wrapper.findAll('button').find((button) => button.text().includes('导入并合并'))
    await importButton!.trigger('click')
    await flushPromises()

    expect(api.listSites).toHaveBeenCalledOnce()
    expect(adapter.refreshSiteContext).not.toHaveBeenCalled()
    expect(success).not.toHaveBeenCalledWith('局点数据包导入完成')
    expect(wrapper.text()).toContain('局点导入任务状态：FAILED')
  })
})

describe('SiteStoragePanel independent field return', () => {
  const trusted = {
    package_sha256: 'c'.repeat(64),
    site_uuid: '11111111-1111-4111-8111-111111111111',
    baseline_id: '22222222-2222-4222-8222-222222222222',
    source_package_id: '33333333-3333-4333-8333-333333333333',
  }
  const returned = 'C:\\packages\\train-run.ncresult'
  const otherFile = 'C:\\packages\\later-run.ncresult'

  function preview(target = 'receiver'): api.SitePackageInspection {
    return {
      site_id: target, target_site_id: target, site_uuid: trusted.site_uuid, site_name: '接收局点',
      package_type: 'collection_return', site_identity_match: true,
      package_id: 'return-id-not-a-source-id', base_revision: 1, file_count: 1,
      conflict_count: 0, conflicts: [], invalid_count: 0, estimated_additional_bytes: 2048,
      can_import: true, contains_credentials: false, credentials_encrypted: false,
      encrypted: false, credential_reentry_count: 0,
    }
  }

  async function chooseTarget(wrapper: VueWrapper, siteId = 'receiver') {
    await wrapper.get('[data-testid="return-target"] .el-select__wrapper').trigger('click')
    await flushPromises()
    const option = wrapper.findAll('.el-select-dropdown__item').find((item) => item.text().includes(`（${siteId}）`))
    expect(option).toBeDefined()
    await option!.trigger('click')
    await flushPromises()
  }

  async function enterPin(wrapper: VueWrapper, pin = trusted) {
    for (const [input, value] of [
      ['return-sha', pin.package_sha256], ['return-site-uuid', pin.site_uuid],
      ['return-baseline', pin.baseline_id], ['return-source-package', pin.source_package_id],
    ]) {
      await wrapper.get(`[data-testid="${input}"]`).setValue(value)
    }
  }

  async function openReturn() {
    vi.mocked(api.listSites).mockResolvedValue([
      site(),
      site({ site_id: 'receiver', display_name: '接收局点', active: false }),
      site({ site_id: 'second', display_name: '另一个局点', active: false }),
    ])
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.get('[data-testid="open-verified-return"]').trigger('click')
    await flushPromises()
    return wrapper
  }

  function pick(path: string) {
    adapter.selectSitePackage.mockResolvedValueOnce({ cancelled: false, path } as never)
  }

  it('uses only manually supplied trust, the explicitly registered target, and the unchanged preview bundle', async () => {
    vi.mocked(api.inspectSitePackage).mockResolvedValue(preview())
    vi.mocked(api.importSite).mockResolvedValue({ task_id: 'return-1', task_type: 'site_import' })
    vi.mocked(tasks.getTask).mockResolvedValueOnce({ status: 'COMPLETED' } as never)
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const wrapper = await openReturn()

    expect(wrapper.get('[data-testid="return-inspect"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeDefined()
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await flushPromises()
    expect(api.inspectSitePackage).not.toHaveBeenCalled()
    for (const selector of ['return-sha', 'return-site-uuid', 'return-baseline', 'return-source-package']) {
      expect((wrapper.get(`[data-testid="${selector}"]`).element as HTMLInputElement).value).toBe('')
    }

    await chooseTarget(wrapper)
    await enterPin(wrapper, { ...trusted, package_sha256: ` ${trusted.package_sha256.toUpperCase()} ` })
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    expect(api.inspectSitePackage).toHaveBeenCalledExactlyOnceWith(returned, 'receiver', trusted, expect.any(AbortSignal))
    expect(wrapper.get('[data-testid="return-verified"]').text()).toContain('独立登记')
    expect(wrapper.get('[data-testid="return-lldp-preview"]').text()).toContain('预检未提供 LLDP 历史统计')
    expect(api.importSite).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    await flushPromises()
    expect(confirm).toHaveBeenCalledOnce()
    expect(api.importSite).toHaveBeenCalledExactlyOnceWith({
      package_path: returned, site_id: 'receiver', return_authority: trusted,
      raw_only: false, conflict_resolutions: [],
    })
    expect(api.activateSite).not.toHaveBeenCalled()
    expect(adapter.openTaskWindow).toHaveBeenCalledWith({ taskId: 'return-1', module: 'logs' })
  })

  it('blocks a FIT-AP identity conflict but permits explicit raw-only import', async () => {
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      ...preview(), conflict_count: 1, conflicts: [{
        conflict_id: 'ap-serial-clash', entity_type: 'ap_entities', entity_id: 'returned-ap',
        field: '__serial_identity__', base_value: null, local_value: 'local-ap',
        returned_value: 'returned-ap', resolvable: false,
      }],
    })
    vi.mocked(api.importSite).mockResolvedValue({ task_id: 'return-raw', task_type: 'site_import' })
    vi.mocked(tasks.getTask).mockResolvedValueOnce({ status: 'COMPLETED' } as never)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const wrapper = await openReturn()
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await chooseTarget(wrapper)
    await enterPin(wrapper)
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="return-identity-conflict"]').text()).toContain('不能合并设备资料')
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('.raw-only-option input').setValue(true)
    expect(wrapper.get('[data-testid="return-lldp-preview"]').text()).toContain('不合并 LLDP 历史')
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    await flushPromises()
    expect(api.importSite).toHaveBeenCalledExactlyOnceWith({
      package_path: returned, site_id: 'receiver', return_authority: trusted,
      raw_only: true, conflict_resolutions: [],
    })
  })

  it('blocks a pending structured recovery but permits explicit raw-only import', async () => {
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      ...preview(), structured_recovery_pending: true,
    })
    vi.mocked(api.importSite).mockResolvedValue({ task_id: 'return-raw', task_type: 'site_import' })
    vi.mocked(tasks.getTask).mockResolvedValueOnce({ status: 'COMPLETED' } as never)
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const wrapper = await openReturn()
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await chooseTarget(wrapper)
    await enterPin(wrapper)
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="return-recovery-pending"]').text()).toContain('暂不能合并结构化数据')
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    expect(api.importSite).not.toHaveBeenCalled()
    await wrapper.get('.raw-only-option input').setValue(true)
    expect(wrapper.get('[data-testid="return-lldp-preview"]').text()).toContain('不合并 LLDP 历史')
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    await flushPromises()
    expect(confirm).toHaveBeenCalledExactlyOnceWith(
      expect.stringContaining('不合并设备资料或 LLDP 历史'),
      '仅导入已核验的原始数据',
      expect.objectContaining({ confirmButtonText: '确认仅导入原始数据' }),
    )
    expect(api.importSite).toHaveBeenCalledExactlyOnceWith({
      package_path: returned, site_id: 'receiver', return_authority: trusted,
      raw_only: true, conflict_resolutions: [],
    })
  })

  it.each([true, false])('does not submit a scope changed during confirmation (initial raw-only: %s)', async (rawOnly) => {
    vi.mocked(api.inspectSitePackage).mockResolvedValue(preview())
    let accept: (value: never) => void = () => undefined
    vi.spyOn(ElMessageBox, 'confirm').mockImplementationOnce(() => new Promise((resolve) => { accept = resolve }))
    const warning = vi.spyOn(ElMessage, 'warning')
    const wrapper = await openReturn()
    await chooseTarget(wrapper)
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await flushPromises()
    await enterPin(wrapper)
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    const scope = wrapper.get('.raw-only-option input')
    if (rawOnly) await scope.setValue(true)
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    await flushPromises()
    await scope.setValue(!rawOnly)
    accept('confirm' as never)
    await flushPromises()
    expect(api.importSite).not.toHaveBeenCalled()
    expect(warning).toHaveBeenCalledWith('导入范围已更改，请重新确认。')
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeUndefined()
  })

  it('reports actual LLDP omissions rather than reusing preview counts', async () => {
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      ...preview(), unsupported_records: 32, deletion_requests: 6,
      lldp_history: { admitted: 0, already_present: 0, skipped: 2, reason: 'ambiguous_batch' },
    })
    vi.mocked(api.importSite).mockResolvedValue({ task_id: 'return-history', task_type: 'site_import' })
    vi.mocked(tasks.getTask).mockResolvedValueOnce({ status: 'COMPLETED' } as never)
    vi.mocked(api.getSiteReturnImportReceipt).mockResolvedValue({
      result: { deletion_requests_ignored: 2, lldp_history: { imported: 0, already_present: 0, skipped: 1, reason: 'existing_history' } },
    })
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const warning = vi.spyOn(ElMessage, 'warning')
    const info = vi.spyOn(ElMessage, 'info')
    const wrapper = await openReturn()
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await chooseTarget(wrapper)
    await enterPin(wrapper)
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('6 项删除标记或基线缺席（不删除）')
    const previewNotice = wrapper.get('[data-testid="return-lldp-preview"]').text()
    expect(previewNotice).toContain('2 条 LLDP 历史预计不合并')
    expect(previewNotice).not.toContain('32')
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    await flushPromises()
    expect(api.getSiteReturnImportReceipt).toHaveBeenCalledExactlyOnceWith('return-history')
    expect(info).toHaveBeenCalledWith('本次回传忽略 2 项删除标记或基线缺席记录；接收端未因这些项目删除数据。')
    expect(warning).toHaveBeenCalledWith(expect.stringContaining('1 条 LLDP 历史未合并（接收局点已有不等价的 LLDP 历史，不覆盖）'))
  })

  it('distinguishes an existing LLDP event from verified original bytes', async () => {
    vi.mocked(api.inspectSitePackage).mockResolvedValue({
      ...preview(), lldp_history: { admitted: 0, already_present: 2, skipped: 0, existing_raw_unverified: 2 },
    })
    vi.mocked(api.importSite).mockResolvedValue({ task_id: 'return-existing-lldp', task_type: 'site_import' })
    vi.mocked(tasks.getTask).mockResolvedValueOnce({ status: 'COMPLETED' } as never)
    vi.mocked(api.getSiteReturnImportReceipt).mockResolvedValue({
      result: { lldp_history: { imported: 0, already_present: 2, skipped: 0, existing_raw_unverified: 1 } },
    })
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const warning = vi.spyOn(ElMessage, 'warning')
    const wrapper = await openReturn()
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await chooseTarget(wrapper)
    await enterPin(wrapper)
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    const notice = wrapper.get('[data-testid="return-lldp-preview"]').text()
    expect(notice).toContain('已有等价记录 2 条')
    expect(notice).toContain('其中 2 条本次未核验原文')
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    await flushPromises()
    expect(warning).toHaveBeenCalledWith(expect.stringContaining('其中 1 条本次未核验原文'))
  })

  it('keeps failed and mislabeled previews from submitting or retrying unpinned', async () => {
    const wrong = { ...trusted, package_sha256: 'b'.repeat(64) }
    vi.mocked(api.inspectSitePackage).mockRejectedValueOnce(new ApiRequestError(
      '回传整包 SHA-256 与独立登记不一致', 409, 'SITE_IMPORT_RETURN_AUTHORITY_MISMATCH',
    )).mockResolvedValueOnce({ ...preview(), target_site_id: 'second' })
    const wrapper = await openReturn()
    await chooseTarget(wrapper)
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await flushPromises()
    await enterPin(wrapper, wrong)
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="return-notice"]').text()).toContain('不一致')
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    expect(api.inspectSitePackage).toHaveBeenCalledExactlyOnceWith(returned, 'receiver', wrong, expect.any(AbortSignal))
    expect(api.importSite).not.toHaveBeenCalled()

    await enterPin(wrapper)
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="return-notice"]').text()).toContain('未确认')
    expect(api.importSite).not.toHaveBeenCalled()
  })

  it('does not submit a previously verified bundle if the site context changes during confirmation', async () => {
    vi.mocked(api.inspectSitePackage).mockResolvedValue(preview())
    let accept: (value: never) => void = () => undefined
    vi.spyOn(ElMessageBox, 'confirm').mockImplementationOnce(() => new Promise((resolve) => { accept = resolve }))
    const wrapper = await openReturn()
    await chooseTarget(wrapper)
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await flushPromises()
    await enterPin(wrapper)
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="return-verified"]').exists()).toBe(true)
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    await flushPromises()

    markSiteContextSwitching()
    setActiveSiteContext({ site_id: 'demo', revision: 'reopened-active-scope' })
    accept('confirm' as never)
    await flushPromises()
    expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeDefined()
    expect(api.importSite).not.toHaveBeenCalled()
  })

  it('refuses a lightweight file in this flow and invalidates a submission rejected by the backend', async () => {
    vi.mocked(api.inspectSitePackage).mockResolvedValue(preview())
    vi.mocked(api.importSite).mockRejectedValueOnce(new ApiRequestError(
      '回传整包 SHA-256 与独立登记不一致', 409, 'SITE_IMPORT_RETURN_AUTHORITY_MISMATCH',
    ))
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const wrapper = await openReturn()
    await chooseTarget(wrapper)
    await enterPin(wrapper)
    pick('C:/packages/train-run.zip')
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="return-notice"]').text()).toContain('.ncresult')
    expect(wrapper.get('[data-testid="return-inspect"]').attributes('disabled')).toBeDefined()
    expect(api.inspectSitePackage).not.toHaveBeenCalled()

    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    await flushPromises()
    expect(api.importSite).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ return_authority: trusted }))
    expect(wrapper.get('[data-testid="return-notice"]').text()).toContain('重新核验')
    await wrapper.get('[data-testid="return-submit"]').trigger('click')
    expect(api.importSite).toHaveBeenCalledOnce()
    expect(adapter.openTaskWindow).not.toHaveBeenCalled()
  })

  it('invalidates on target, package, all four fields, committed context and delayed responses', async () => {
    vi.mocked(api.inspectSitePackage).mockImplementation(async (_path, target) => preview(target))
    const wrapper = await openReturn()
    await chooseTarget(wrapper)
    pick(returned)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await flushPromises()
    await enterPin(wrapper)

    async function inspect() {
      await wrapper.get('[data-testid="return-inspect"]').trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeUndefined()
    }
    function invalidated() {
      expect(wrapper.get('[data-testid="return-submit"]').attributes('disabled')).toBeDefined()
      expect(wrapper.find('[data-testid="return-verified"]').exists()).toBe(false)
    }

    for (const [selector, value] of [
      ['return-sha', trusted.package_sha256], ['return-site-uuid', trusted.site_uuid],
      ['return-baseline', trusted.baseline_id], ['return-source-package', trusted.source_package_id],
    ]) {
      await inspect()
      const input = wrapper.get(`[data-testid="${selector}"]`)
      await input.setValue('incorrect')
      invalidated()
      await input.setValue(value)
      invalidated() // reverting a field does not resurrect old confirmation
    }
    await inspect()
    await chooseTarget(wrapper, 'second')
    invalidated()
    await inspect()
    pick(otherFile)
    await wrapper.get('[data-testid="return-pick-package"]').trigger('click')
    await flushPromises()
    invalidated()

    let completeOld: (value: api.SitePackageInspection) => void = () => undefined
    vi.mocked(api.inspectSitePackage).mockImplementationOnce(() => new Promise((resolve) => { completeOld = resolve }))
    await wrapper.get('[data-testid="return-inspect"]').trigger('click')
    await flushPromises()
    const oldSignal = vi.mocked(api.inspectSitePackage).mock.lastCall?.[3]
    expect(oldSignal?.aborted).toBe(false)
    markSiteContextSwitching()
    await flushPromises()
    expect(oldSignal?.aborted).toBe(true)
    setActiveSiteContext({ site_id: 'second', revision: 'changed' })
    completeOld(preview('second'))
    await flushPromises()
    invalidated()
    await inspect()
    window.dispatchEvent(new CustomEvent('netconsole:current-site-changed'))
    await flushPromises()
    invalidated()
    expect(api.importSite).not.toHaveBeenCalled()
  })
})


describe('mature site storage in V2 product', () => {
  const siteA = '9007199254740993'
  const launchA = 'a'.repeat(32)
  const siteB = '7'
  const launchB = 'b'.repeat(32)
  function bind(siteId: string, launchId: string, displayName: string) {
    runtimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId, launchId } })
    vi.mocked(integer.getIntegerRuntimeReady).mockResolvedValue({
      model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
      profile: 'persistent-readonly', site_id: siteId, launch_id: launchId,
    })
    vi.mocked(integer.getIntegerCatalogSiteProfile).mockResolvedValue({
      site_id: siteId, launch_id: launchId, site_profile: { site_id: siteId, display_name: displayName, line_org_id: 1 },
    })
  }
  it('shows trusted current site and directs switching to actual native menu without legacy API or exposed internal IDs', async () => {
    setSiteContextMode('v2-product')
    bind(siteA, launchA, '杭州9号线')
    const wrapper = mountPanel({ global: { directives: { loading: () => undefined } } })
    await flushPromises()
    expect(wrapper.text()).toContain('杭州9号线')
    expect(wrapper.text()).toContain('局点”菜单')
    expect(wrapper.text()).not.toContain(siteA)
    expect(wrapper.text()).not.toContain(launchA)
    expect(wrapper.find('[data-testid="create-site"]').exists()).toBe(false)
    expect(api.listSites).not.toHaveBeenCalled()
    expect(api.getDataRoot).not.toHaveBeenCalled()
    await (wrapper.vm as unknown as { requestSwitch: (value: string) => Promise<void> }).requestSwitch(siteB)
    expect(api.activateSite).not.toHaveBeenCalled()
    expect(adapter.restartBackend).not.toHaveBeenCalled()
    emitRuntimeState('starting')
    await flushPromises()
    expect(wrapper.text()).not.toContain('杭州9号线')
    bind(siteB, launchB, '杭州10号线')
    emitRuntimeState('ready')
    await flushPromises()
    expect(wrapper.text()).toContain('杭州10号线')
    expect(wrapper.text()).not.toContain('杭州9号线')
    bind(siteA, 'c'.repeat(32), '杭州9号线')
    emitRuntimeState('ready')
    await flushPromises()
    expect(wrapper.text()).toContain('杭州9号线')
    expect(wrapper.text()).not.toContain('杭州10号线')
    expect(api.listSites).not.toHaveBeenCalled()
  })
  it('shows actual verified copy inventory separately from writable source and copies a scoped receipt',async()=>{
    setSiteContextMode('v2-product')
    bind(siteA,launchA,'杭州9号线')
    const copyVerification={scope:'STOPPED_SOURCE_MANIFEST_VERIFIED_ON_OPEN' as const,
      manifest_sha256:'c'.repeat(64),file_count:9,directory_count:4,total_bytes:172045}
    vi.mocked(integer.getIntegerRuntimeReady).mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',
      site_id:siteA,launch_id:launchA,stopped_copy_readonly:true,copy_verification:copyVerification,
      // A contradictory writer flag must not turn a copy into a writable product.
      site_create_enabled:true,site_rename_enabled:true,site_health_check_enabled:true,
    })
    const wrapper=mountPanel({global:{directives:{loading:()=>undefined}}})
    await flushPromises()
    expect(wrapper.text()).toContain('独立整站只读副本')
    expect(wrapper.text()).toContain('9 个文件、4 个目录')
    expect(wrapper.text()).toContain('172045 字节')
    expect(wrapper.text()).toContain(copyVerification.manifest_sha256)
    expect(wrapper.text()).toContain('不代表全部业务采集事实完整')
    expect(wrapper.text()).not.toContain('停止后复制整站 Data')
    expect(wrapper.text()).not.toContain('切换已登记局点')
    expect(wrapper.find('[data-testid="create-product-site"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="rename-product-site"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="check-product-databases"]').exists()).toBe(false)
    await wrapper.get('[data-testid="copy-stopped-copy-verification"]').trigger('click')
    await flushPromises()
    expect(JSON.parse(adapter.writeClipboardText.mock.lastCall![0])).toMatchObject({site_name:'杭州9号线',...copyVerification})
    expect(JSON.parse(adapter.writeClipboardText.mock.lastCall![0]).site_id).toBeUndefined()
    const calls=adapter.writeClipboardText.mock.calls.length
    emitRuntimeState('starting')
    await flushPromises()
    expect(wrapper.find('[data-testid="stopped-copy-verification"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain(copyVerification.manifest_sha256)
    bind(siteB,launchB,'杭州10号线')
    emitRuntimeState('ready')
    await flushPromises()
    expect(wrapper.text()).toContain('杭州10号线')
    expect(wrapper.text()).not.toContain('独立整站只读副本')
    expect(wrapper.find('[data-testid="copy-stopped-copy-verification"]').exists()).toBe(false)
    expect(adapter.writeClipboardText.mock.calls.length).toBe(calls)
  })
  it('does not present an invented verified file inventory when a copy summary is malformed',async()=>{
    setSiteContextMode('v2-product')
    bind(siteA,launchA,'杭州9号线')
    vi.mocked(integer.getIntegerRuntimeReady).mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',
      site_id:siteA,launch_id:launchA,stopped_copy_readonly:true,
      copy_verification:{scope:'STOPPED_SOURCE_MANIFEST_VERIFIED_ON_OPEN',manifest_sha256:'bad',file_count:1,directory_count:1,total_bytes:-1},
    })
    const wrapper=mountPanel({global:{directives:{loading:()=>undefined}}})
    await flushPromises()
    expect(wrapper.text()).toContain('当前副本核验摘要未能确认')
    expect(wrapper.text()).not.toContain('打开时已按独立源清单逐文件核验')
    expect(wrapper.find('[data-testid="copy-stopped-copy-verification"]').exists()).toBe(false)
  })
  it('creates a new integer site from name only and confirmed active primary without legacy calls',async()=>{
    setSiteContextMode('v2-product')
    bind(siteA,launchA,'杭州9号线')
    vi.mocked(integer.getIntegerRuntimeReady).mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',
      site_id:siteA,launch_id:launchA,site_create_enabled:true,
    })
    const prompt=vi.spyOn(ElMessageBox,'prompt').mockResolvedValue({value:'测试新局点',action:'confirm'} as never)
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValueOnce('confirm' as never)
    vi.mocked(integer.createIntegerProductSite).mockResolvedValue({site_id:siteA,launch_id:launchA,created_site_id:'9007199254740994',restart_required:true})
    const wrapper=mountPanel({global:{directives:{loading:()=>undefined}}})
    await flushPromises()
    await wrapper.get('[data-testid="create-product-site"]').trigger('click')
    await flushPromises()
    expect(prompt).toHaveBeenCalledTimes(1)
    expect(integer.createIntegerProductSite).toHaveBeenCalledWith(siteA,launchA,'测试新局点')
    expect(api.createSite).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('9007199254740994')
  })
  it('renames the exact active V2 site through native API and refreshes its displayed label',async()=>{
    setSiteContextMode('v2-product')
    bind(siteA,launchA,'杭州9号线')
    vi.mocked(integer.getIntegerRuntimeReady).mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',
      site_id:siteA,launch_id:launchA,site_rename_enabled:true,
    })
    vi.spyOn(ElMessageBox,'prompt').mockResolvedValue({value:'杭州9号线维护局点',action:'confirm'} as never)
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValueOnce('confirm' as never)
    vi.mocked(integer.renameIntegerProductSite).mockImplementation(async()=>{
      vi.mocked(integer.getIntegerCatalogSiteProfile).mockResolvedValue({
        site_id:siteA,launch_id:launchA,site_profile:{site_id:siteA,display_name:'杭州9号线维护局点',line_org_id:1},
      })
      return {site_id:siteA,launch_id:launchA,display_name:'杭州9号线维护局点'}
    })
    const wrapper=mountPanel({global:{directives:{loading:()=>undefined}}})
    await flushPromises()
    await wrapper.get('[data-testid="rename-product-site"]').trigger('click')
    await flushPromises()
    expect(integer.renameIntegerProductSite).toHaveBeenCalledWith(siteA,launchA,'杭州9号线','杭州9号线维护局点')
    expect(wrapper.text()).toContain('杭州9号线维护局点')
    expect(api.updateSite).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain(siteA)
  })
  it('performs only an explicit scoped database health check and shows timeout/issue without claiming Raw completeness',async()=>{
    setSiteContextMode('v2-product')
    bind(siteA,launchA,'杭州9号线')
    vi.mocked(integer.getIntegerRuntimeReady).mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',
      site_id:siteA,launch_id:launchA,site_health_check_enabled:true,
    })
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValueOnce('confirm' as never)
    vi.mocked(integer.checkIntegerSiteDatabaseHealth).mockResolvedValue({site_id:siteA,launch_id:launchA,
      scope:'SQLITE_STRUCTURE_AND_LOCAL_FOREIGN_KEYS_ONLY',checked_at:'2026-12-23T05:10:00Z',volume:{total_bytes:1048576,free_bytes:524288},databases:[
        {domain:'static',bytes:4096,status:'OK'},{domain:'dynamic',bytes:4096,status:'OK'},
        {domain:'tasks',bytes:8192,status:'ISSUES'},{domain:'history',bytes:8192,status:'TIMEOUT'},
      ]})
    const wrapper=mountPanel({global:{directives:{loading:()=>undefined}}})
    await flushPromises()
    expect(integer.checkIntegerSiteDatabaseHealth).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="check-product-databases"]').trigger('click')
    await flushPromises()
    expect(integer.checkIntegerSiteDatabaseHealth).toHaveBeenCalledWith(siteA,launchA,expect.any(AbortSignal))
    const report=wrapper.get('[data-testid="product-db-health"]').text()
    expect(report).toContain('发现结构或外键问题（未修复）')
    expect(report).toContain('检查超时（未验收）')
    expect(report).toContain('不是 Raw 或整站历史完整性验收')
    expect(report).toContain('四库主文件合计：24.0 KB')
    expect(report).toContain('整个卷，不是局点总占用')
    expect(adapter.writeClipboardText).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="copy-product-db-health"]').trigger('click')
    await flushPromises()
    const saved=JSON.parse(adapter.writeClipboardText.mock.lastCall![0])
    expect(saved.site_name).toBe('杭州9号线')
    expect(saved.database_main_file_bytes).toBe(24576)
    expect(saved.volume).toEqual({total_bytes:1048576,free_bytes:524288})
    expect(saved.databases.map((row:{status:string})=>row.status)).toEqual(['OK','OK','ISSUES','TIMEOUT'])
    expect(saved.site_id).toBeUndefined()
    expect(saved.launch_id).toBeUndefined()
    emitRuntimeState('starting')
    await flushPromises()
    expect(wrapper.find('[data-testid="copy-product-db-health"]').exists()).toBe(false)
    expect(api.auditSite).not.toHaveBeenCalled()
  })
  it('releases a health read on runtime rebind and never lets its old same-scope result overwrite a newer check',async()=>{
    setSiteContextMode('v2-product')
    bind(siteA,launchA,'杭州9号线')
    vi.mocked(integer.getIntegerRuntimeReady).mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',
      site_id:siteA,launch_id:launchA,site_health_check_enabled:true,
    })
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValue('confirm' as never)
    type Health=Awaited<ReturnType<typeof integer.checkIntegerSiteDatabaseHealth>>
    const make=(bytes:number):Health=>({site_id:siteA,launch_id:launchA,
      scope:'SQLITE_STRUCTURE_AND_LOCAL_FOREIGN_KEYS_ONLY',checked_at:'2026-12-23T05:10:00Z',volume:null,
      databases:(['static','dynamic','tasks','history'] as const).map(domain=>({domain,bytes,status:'OK'}))})
    let resolveOld!:(value:Health)=>void
    let resolveNew!:(value:Health)=>void
    vi.mocked(integer.checkIntegerSiteDatabaseHealth)
      .mockImplementationOnce(()=>new Promise(resolve=>{resolveOld=resolve}))
      .mockImplementationOnce(()=>new Promise(resolve=>{resolveNew=resolve}))
    const wrapper=mountPanel({global:{directives:{loading:()=>undefined}}})
    await flushPromises()
    await wrapper.get('[data-testid="check-product-databases"]').trigger('click')
    await flushPromises()
    const stale=vi.mocked(integer.checkIntegerSiteDatabaseHealth).mock.lastCall?.[2]
    expect(stale?.aborted).toBe(false)
    expect(wrapper.get('[data-testid="check-product-databases"]').attributes('disabled')).toBeDefined()
    emitRuntimeState('starting')
    await flushPromises()
    expect(stale?.aborted).toBe(true)
    // The same scope can be exposed again; request identity, not ids alone, must decide.
    emitRuntimeState('ready')
    await flushPromises()
    expect(wrapper.get('[data-testid="check-product-databases"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="check-product-databases"]').trigger('click')
    await flushPromises()
    const fresh=vi.mocked(integer.checkIntegerSiteDatabaseHealth).mock.lastCall?.[2]
    expect(fresh?.aborted).toBe(false)
    resolveOld(make(1024))
    await flushPromises()
    expect(wrapper.find('[data-testid="product-db-health"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="check-product-databases"]').attributes('disabled')).toBeDefined()
    resolveNew(make(2048))
    await flushPromises()
    expect(wrapper.get('[data-testid="product-db-health"]').text()).toContain('四库主文件合计：8.0 KB')
    expect(wrapper.get('[data-testid="check-product-databases"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
  it('invalidates health confirmation before a request and aborts an outstanding read on unmount',async()=>{
    setSiteContextMode('v2-product')
    bind(siteA,launchA,'杭州9号线')
    vi.mocked(integer.getIntegerRuntimeReady).mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',
      site_id:siteA,launch_id:launchA,site_health_check_enabled:true,
    })
    let confirmOld!:(value:never)=>void
    vi.spyOn(ElMessageBox,'confirm').mockImplementationOnce(()=>new Promise(resolve=>{confirmOld=resolve as (value:never)=>void}))
    const wrapper=mountPanel({global:{directives:{loading:()=>undefined}}})
    await flushPromises()
    await wrapper.get('[data-testid="check-product-databases"]').trigger('click')
    emitRuntimeState('starting')
    await flushPromises()
    emitRuntimeState('ready')
    await flushPromises()
    confirmOld('confirm' as never)
    await flushPromises()
    expect(integer.checkIntegerSiteDatabaseHealth).not.toHaveBeenCalled()
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValueOnce('confirm' as never)
    vi.mocked(integer.checkIntegerSiteDatabaseHealth).mockImplementationOnce(()=>new Promise(()=>{}))
    await wrapper.get('[data-testid="check-product-databases"]').trigger('click')
    await flushPromises()
    const signal=vi.mocked(integer.checkIntegerSiteDatabaseHealth).mock.lastCall?.[2]
    expect(signal?.aborted).toBe(false)
    wrapper.unmount()
    expect(signal?.aborted).toBe(true)
  })
  it('disables refresh while rebinding and drops an old delayed profile even if its previous binding still exists', async () => {
    setSiteContextMode('v2-product')
    bind(siteA, launchA, '杭州9号线')
    let resolveOld!: (value: Awaited<ReturnType<typeof integer.getIntegerCatalogSiteProfile>>) => void
    vi.mocked(integer.getIntegerCatalogSiteProfile).mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
    const wrapper = mountPanel({ global: { directives: { loading: () => undefined } } })
    await flushPromises()
    const staleSignal = vi.mocked(integer.getIntegerCatalogSiteProfile).mock.lastCall?.[1]?.signal
    const readyReadCount = vi.mocked(integer.getIntegerRuntimeReady).mock.calls.length
    emitRuntimeState('starting')
    await flushPromises()
    expect(staleSignal?.aborted).toBe(true)
    expect(wrapper.get('[data-testid="refresh-product-site"]').attributes('disabled')).toBeDefined()
    // Exposed refresh via parent may still be called while the UI button is disabled.
    await (wrapper.vm as unknown as { reload: () => Promise<void> }).reload()
    resolveOld({ site_id: siteA, launch_id: launchA, site_profile: { site_id: siteA, display_name: '旧响应', line_org_id: 1 } })
    await flushPromises()
    expect(vi.mocked(integer.getIntegerRuntimeReady).mock.calls).toHaveLength(readyReadCount)
    expect(wrapper.text()).not.toContain('旧响应')
    expect(wrapper.text()).toContain('暂不可读取')
    bind(siteB, launchB, '杭州10号线')
    emitRuntimeState('ready')
    await flushPromises()
    expect(wrapper.get('[data-testid="refresh-product-site"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).toContain('杭州10号线')
    expect(wrapper.text()).not.toContain('旧响应')
    expect(api.listSites).not.toHaveBeenCalled()
  })

  it('rejects a foreign response and stays in V2 mode if the binding disappears', async () => {
    setSiteContextMode('v2-product')
    bind(siteA, launchA, '杭州9号线')
    vi.mocked(integer.getIntegerCatalogSiteProfile).mockResolvedValue({
      site_id: siteB, launch_id: launchB, site_profile: { site_id: siteB, display_name: 'Foreign site', line_org_id: 1 },
    })
    const wrapper = mountPanel({ global: { directives: { loading: () => undefined } } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('Foreign site')
    expect(wrapper.text()).toContain('当前局点读取失败')
    runtimeConfig.mockReturnValue({ hostType: 'electron' })
    emitRuntimeState('ready')
    await flushPromises()
    expect(wrapper.text()).toContain('当前 V2 局点尚未就绪')
    expect(api.listSites).not.toHaveBeenCalled()
    expect(api.getDataRoot).not.toHaveBeenCalled()
  })
})
