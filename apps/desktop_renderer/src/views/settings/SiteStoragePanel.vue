<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowDown, MoreFilled } from '@element-plus/icons-vue'

import { activateSite, applySiteCleanup, applySiteRetention, auditSite, createSite, exportSite, exportLightweightBundle, getDataRoot, getLatestSiteAudit, getLatestSiteRetention, getSiteReturnImportReceipt, importSite, inspectSitePackage, listSites, migrateDataRoot, migrateSite, preflightSiteActivation, prepareSiteCleanup, rebuildDemoSite, scanSiteRetention, trashSite, updateSite, validateDataRoot, type DataRootSnapshot, type SiteCollectionReturnAuthority, type SiteConflictChoice, type SiteConflictResolution, type SitePackageInspection, type SitePackageType, type SiteRecord, type SiteRetentionCandidate, type SiteRetentionReport, type SiteReturnLldpCounts } from '../../api/siteStorage'
import { ApiRequestError, apiErrorDetail } from '../../api/client'
import { getPlatformAdapter, getRuntimeConfig, getPlatformRuntimeStatus, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { createIntegerProductSite, renameIntegerProductSite, checkIntegerSiteDatabaseHealth, type IntegerSiteDatabaseHealthResult, type IntegerStoppedCopyVerification, getIntegerCatalogSiteProfile, getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { identity } from '../devices/deviceInventoryIdentity'
import { getTask } from '../../api/tasks'
import { changeTerminalMigrationDisplay, previewTerminalMigrationDisplay, type TerminalMigrationDisplay } from '../../api/terminal'
import { useConfirm } from '../../components/feedback/useConfirm'
import { activeSiteContext, getSiteContextSnapshot, refreshSiteContext, siteContextState, siteContextMode } from '../../stores/siteContext'
import { useWorkspaceStore } from '../../stores/workspace'
import { coordinateSiteSwitch, LEGACY_SITE_CONTEXT_CHANGED_EVENT, notifySiteContextChanged, SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'
import { UI_PREFERENCE_KEYS } from '../../../../desktop_electron/src/shared/bridge'
import { loadUiPreference, saveUiPreference } from '../../platform/uiPreferences'
import { t } from '../../i18n/runtime'

const props = defineProps<{ focused?: boolean; switchBlocked?: boolean }>()

const sites = ref<SiteRecord[]>([])
const selectedBundleSites = ref<string[]>([])
const root = ref<DataRootSnapshot | null>(null)
const loading = ref(false)
const busy = ref(false)
const terminalDisplay = ref<TerminalMigrationDisplay | null>(null)
const terminalDisplayVisible = ref(false)
const displayLabels: Record<string, string> = {
  font_family: '字体', font_size: '字号', foreground: '文字颜色',
  background: '背景颜色', cursor_color: '光标颜色', encoding: '编码',
}

async function openTerminalMigration(): Promise<void> {
  try {
    terminalDisplay.value = await previewTerminalMigrationDisplay()
    terminalDisplayVisible.value = true
  } catch (cause) {
    showError(cause, '无法读取局点终端配置')
  }
}

async function confirmTerminalMigration(action: 'apply' | 'restore'): Promise<void> {
  const preview = terminalDisplay.value
  if (!preview) return
  const title = action === 'apply' ? '应用到当前局点终端' : '恢复应用前的终端配置'
  try {
    await ElMessageBox.confirm('新建或重新打开的终端会话将使用更新后的局点配置。', title, { confirmButtonText: '确认', cancelButtonText: '取消' })
  } catch { return }
  busy.value = true
  try {
    terminalDisplay.value = await changeTerminalMigrationDisplay(action, preview.token)
    ElMessage.success(action === 'apply' ? '已应用当前局点终端配置' : '已恢复当前局点终端配置')
  } catch (cause) {
    showError(cause, '局点终端配置更新失败')
  } finally { busy.value = false }
}
const restartingApplication = ref(false)
const error = ref('')
interface BlockingTask {
  task_id: string
  task_type: string
  task_name: string
  status: string
  blocking_reason: string
}
const blockingTasks = ref<BlockingTask[]>([])
const importDialogVisible = ref(false)
const importInspection = ref<SitePackageInspection | null>(null)
const importPackagePath = ref('')
const importMode = ref<'new' | 'replace' | 'merge'>('new')
const engineeringMerge = computed(() => [2, 3].includes(importInspection.value?.ap_design_engineering?.schema_version ?? 0))
const migrationDomainNames: Record<string, string> = {
  device_archive: '设备档案',
  table_preferences: '表格设置',
  rail_base: '轨道交通基础资料',
  organization: '组织结构',
  ap_design: 'AP 布点设计',
  trackside_projection: '轨旁 AP 业务',
}
const importSiteId = ref('')
const importDisplayName = ref('')
const importTargetSiteId = ref('')
const engineeringInspection = ref<SitePackageInspection | null>(null)
const engineeringChecking = ref(false)
let engineeringGeneration = 0
watch([importPackagePath, importTargetSiteId, importMode, importDialogVisible], () => {
  engineeringGeneration += 1
  engineeringInspection.value = null
  engineeringChecking.value = false
}, { flush: 'sync' })
const engineeringTargetMerge = computed(() => engineeringMerge.value && importMode.value === 'replace')
const shownInspection = computed(() => engineeringTargetMerge.value
  ? engineeringInspection.value : importInspection.value)
const engineeringPreviewReady = computed(() => Boolean(engineeringInspection.value?.can_import
  && engineeringInspection.value.engineering_merge?.preview_token))

const importRawOnly = ref(false)
const returnLldpPreview = computed(() => importInspection.value?.lldp_history)
const unresolvedIdentity = computed(() => importInspection.value?.conflicts.some((item) => item.resolvable === false) ?? false)
const importIdentityBlocked = computed(() => unresolvedIdentity.value && !importRawOnly.value)
const structuredRecoveryPending = computed(() => importInspection.value?.structured_recovery_pending === true)
const structuredRecoveryBlocked = computed(() => structuredRecoveryPending.value && !importRawOnly.value)
const conflictChoices = ref<Record<string, { choice: SiteConflictChoice; manualValue: string }>>({})

const verifiedReturnMode = ref(false)
const returnInspecting = ref(false)
const returnPicking = ref(false)
const returnConfirming = ref(false)
const returnNotice = ref('')
const emptyReturnAuthority = (): SiteCollectionReturnAuthority => ({
  package_sha256: '', site_uuid: '', baseline_id: '', source_package_id: '',
})
const returnAuthorityInput = ref(emptyReturnAuthority())
interface ReturnPreviewRequest {
  path: string
  target: string
  authority: SiteCollectionReturnAuthority
}
const verifiedReturnPreview = ref<ReturnPreviewRequest | null>(null)
const registeredReturnTarget = computed(() => sites.value.find((site) => site.site_id === importTargetSiteId.value))
const returnPackageName = computed(() => importPackagePath.value.split(/[\\/]/).pop() || '')
const uuidPattern = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/
const returnAuthority = computed<SiteCollectionReturnAuthority | null>(() => {
  const authority = {
    package_sha256: returnAuthorityInput.value.package_sha256.trim().toLowerCase(),
    site_uuid: returnAuthorityInput.value.site_uuid.trim(),
    baseline_id: returnAuthorityInput.value.baseline_id.trim(),
    source_package_id: returnAuthorityInput.value.source_package_id.trim(),
  }
  return /^[0-9a-f]{64}$/.test(authority.package_sha256)
    && authority.site_uuid.length > 0 && authority.site_uuid.length <= 64
    && !/[\s\u0000-\u001f\u007f]/.test(authority.site_uuid)
    && uuidPattern.test(authority.baseline_id)
    && uuidPattern.test(authority.source_package_id) ? authority : null
})
const returnReadyToInspect = computed(() =>
  Boolean(root.value?.persistent && registeredReturnTarget.value && returnAuthority.value
    && /\.ncresult$/i.test(returnPackageName.value) && siteContextState.value !== 'switching'),
)
let returnInspectionGeneration = 0
let returnPickerGeneration = 0
let returnAbort: AbortController | undefined

function invalidateVerifiedReturn(notice = ''): void {
  if (!verifiedReturnMode.value) return
  returnInspectionGeneration += 1
  returnAbort?.abort()
  returnAbort = undefined
  returnInspecting.value = false
  verifiedReturnPreview.value = null
  importInspection.value = null
  conflictChoices.value = {}
  importRawOnly.value = false
  returnNotice.value = notice
}

watch([
  () => importTargetSiteId.value,
  () => importPackagePath.value,
  () => returnAuthorityInput.value.package_sha256,
  () => returnAuthorityInput.value.site_uuid,
  () => returnAuthorityInput.value.baseline_id,
  () => returnAuthorityInput.value.source_package_id,
  () => registeredReturnTarget.value?.path,
  () => registeredReturnTarget.value?.site_id,
  () => registeredReturnTarget.value?.registry_revision,
  () => root.value?.data_root,
  () => root.value?.active_site_id,
  () => root.value?.persistent,
  () => activeSiteContext.value?.siteId,
  () => activeSiteContext.value?.revision,
  () => siteContextState.value === 'switching',
], () => invalidateVerifiedReturn(), { flush: 'sync' })

watch(importDialogVisible, (visible) => {
  if (visible || !verifiedReturnMode.value) return
  invalidateVerifiedReturn()
  returnPickerGeneration += 1
  returnPicking.value = false
  returnAuthorityInput.value = emptyReturnAuthority()
  importPackagePath.value = ''
  importTargetSiteId.value = ''
  verifiedReturnMode.value = false
}, { flush: 'sync' })
const editDialogVisible = ref(false)
const editMode = ref<'full' | 'rename'>('full')
const editingSite = ref<SiteRecord | null>(null)
const editForm = ref({ display_name: '', line_name: '', project_type: '' })
const retentionDialogVisible = ref(false)
const retentionSite = ref<SiteRecord | null>(null)
const retentionReport = ref<SiteRetentionReport | null>(null)
const retentionSelectedIds = ref<string[]>([])
const retentionBusy = ref(false)
const projectTypeOptions = ['PIS车地无线系统', '信号系统', '通信系统', '综合监控系统', '其他']
const desktopOnly = getPlatformAdapter().hostType === 'electron'
const { confirm: confirmAction } = useConfirm()
const workspace = useWorkspaceStore()
const panelRoot = ref<HTMLElement | null>(null)
let panelMounted = false
let reloadGeneration = 0
let queuedTraySiteId = ''
let traySwitchPromise: Promise<void> | undefined

const retentionGroups = computed(() => {
  const candidates = retentionReport.value?.candidates || []
  return [
    { key: 'expired-raw', title: '过期原始包/日志', categories: ['expired_raw'] },
    { key: 'history-backup', title: '历史数据库备份', categories: ['history_backup'] },
    { key: 'outdated-database', title: '过时数据库版本', categories: ['outdated_database', 'current_database'] },
    { key: 'task-history', title: '数据库历史记录/空间压缩', categories: ['task_history'] },
  ].map((group) => ({
    ...group,
    candidates: candidates.filter((candidate) => group.categories.includes(candidate.category)),
  }))
})

const selectedRetentionCandidates = computed(() => {
  const selected = new Set(retentionSelectedIds.value)
  return (retentionReport.value?.candidates || []).filter(
    (candidate) => selected.has(candidate.candidate_id) && candidate.safe,
  )
})

const selectedRetentionBytes = computed(() => selectedRetentionCandidates.value.reduce(
  (total, candidate) => total + candidate.estimated_release_bytes,
  0,
))

// The product's native Main menu owns its protected site roster and switching.
// This page may read the current exact binding only; it must never activate
// a V2 site through legacy API or manufacture a roster from arbitrary IDs.
const productMode = ref(Boolean(getRuntimeConfig().integerPersistentReadOnly)
  || siteContextMode.value === 'v2-product')
const productSite = ref<{ siteId: string; launchId: string; displayName: string; copyReadonly:boolean; copyVerification?:IntegerStoppedCopyVerification; canCreate:boolean; canRename:boolean; canHealthCheck:boolean }>()
const productHealth=ref<IntegerSiteDatabaseHealthResult>()
const productHealthChecking=ref(false)
let healthRead:AbortController|undefined
const productRuntimeReady = ref(getPlatformRuntimeStatus().state === 'ready')
let productRead: AbortController | undefined
let stopRuntimeStatus: (() => void) | undefined
function clearProductSite(): void {
  productRead?.abort()
  productRead = undefined
  productSite.value = undefined
  healthRead?.abort()
  healthRead=undefined
  productHealthChecking.value=false
  productHealth.value=undefined
  loading.value = false
  error.value = ''
}
async function reloadProductSite(): Promise<void> {
  clearProductSite()
  // Startup/rebind retains the preceding runtime config until the new owner
  // becomes ready. Never use that still-addressable prior binding to refresh.
  if (!productRuntimeReady.value || getPlatformRuntimeStatus().state !== 'ready') return
  const runtime = getRuntimeConfig()
  const binding = runtime.hostType === 'electron' ? runtime.integerPersistentReadOnly : undefined
  if (!binding) {
    error.value = '当前 V2 局点尚未就绪'
    return
  }
  const request = productRead = new AbortController()
  loading.value = true
  try {
    const ready = await getIntegerRuntimeReady(request.signal)
    if (request.signal.aborted || !productRuntimeReady.value || getPlatformRuntimeStatus().state !== 'ready') return
    if (ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1
      || ready.profile !== 'persistent-readonly' || ready.status !== 'ready'
      || identity(ready.site_id) !== binding.siteId || ready.launch_id !== binding.launchId) {
      throw new Error('当前 V2 局点尚未通过就绪校验')
    }
    const profile = await getIntegerCatalogSiteProfile(binding.siteId, { signal: request.signal })
    if (request.signal.aborted || !productRuntimeReady.value || getPlatformRuntimeStatus().state !== 'ready') return
    const latest = getRuntimeConfig().integerPersistentReadOnly
    if (latest?.siteId !== binding.siteId || latest?.launchId !== binding.launchId
      || identity(profile.site_id) !== binding.siteId || profile.launch_id !== binding.launchId
      || identity(profile.site_profile.site_id) !== binding.siteId
      || !profile.site_profile.display_name.trim()) throw new Error('局点已变更，请重新读取')
    const copyReadonly=ready.stopped_copy_readonly===true
    const verification=ready.copy_verification
    const validVerification=copyReadonly&&verification?.scope==='STOPPED_SOURCE_MANIFEST_VERIFIED_ON_OPEN'
      &&typeof verification.manifest_sha256==='string'&&/^[a-f0-9]{64}$/.test(verification.manifest_sha256)
      &&Number.isSafeInteger(verification.file_count)&&verification.file_count>=5
      &&Number.isSafeInteger(verification.directory_count)&&verification.directory_count>=4
      &&verification.file_count+verification.directory_count<=8192
      &&Number.isSafeInteger(verification.total_bytes)&&verification.total_bytes>=0&&verification.total_bytes<=2**40
    productSite.value = { ...binding, displayName: profile.site_profile.display_name, copyReadonly,
      copyVerification:validVerification?verification:undefined,canCreate:!copyReadonly&&ready.site_create_enabled===true,
      canRename:!copyReadonly&&ready.site_rename_enabled===true,canHealthCheck:!copyReadonly&&ready.site_health_check_enabled===true }
  } catch {
    if (!request.signal.aborted) error.value = '当前局点读取失败，请刷新或检查局点菜单'
  } finally {
    if (!request.signal.aborted) loading.value = false
  }
}
function enterProductMode(): void {
  productMode.value = true
  reloadGeneration += 1
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.removeEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  void reloadProductSite()
}
watch(siteContextMode, mode => {
  if (mode === 'v2-product' && !productMode.value) enterProductMode()
}, { flush: 'sync' })

onMounted(() => {
  panelMounted = true
  stopRuntimeStatus = onPlatformRuntimeStatusChanged(status => {
    productRuntimeReady.value = status.state === 'ready'
    if (status.state === 'ready' && (productMode.value || getRuntimeConfig().integerPersistentReadOnly)) enterProductMode()
    else if (productMode.value) clearProductSite()
  })
  if (productMode.value) {
    void reloadProductSite()
    return
  }
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.addEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  if (desktopOnly) void reload().catch(() => undefined)
})
onBeforeUnmount(() => {
  panelMounted = false
  clearProductSite()
  stopRuntimeStatus?.()
  invalidateVerifiedReturn()
  returnPickerGeneration += 1
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.removeEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
})

function handleSiteContextChanged(): void {
  if (productMode.value) return
  invalidateVerifiedReturn('当前局点上下文已改变，请重新核验。')
  if (busy.value) return
  void reload({ reportError: false }).catch(() => undefined)
}

async function reload(options: { reportError?: boolean } = {}): Promise<void> {
  if (productMode.value) return reloadProductSite()
  const generation = ++reloadGeneration
  if (panelMounted) {
    loading.value = true
    error.value = ''
  }
  try {
    const [sitesResult, rootResult] = await Promise.allSettled([listSites(), getDataRoot()])
    if (!panelMounted || generation !== reloadGeneration) return
    const failures: string[] = []
    if (sitesResult.status === 'fulfilled') {
      sites.value = sitesResult.value
      const known = new Set(sitesResult.value.map((site) => site.site_id))
      selectedBundleSites.value = selectedBundleSites.value.filter((siteId) => known.has(siteId))
    }
    else failures.push(`局点列表（${sitesResult.reason instanceof Error ? sitesResult.reason.message : '未知错误'}）`)
    if (rootResult.status === 'fulfilled') root.value = rootResult.value
    else failures.push(`数据路径（${rootResult.reason instanceof Error ? rootResult.reason.message : '未知错误'}）`)
    if (failures.length) throw new Error(`部分数据刷新失败，已保留最后成功数据。失败项目：${failures.join('、')}`)
  } catch (cause) {
    if (panelMounted && generation === reloadGeneration && options.reportError !== false) {
      showError(cause, '局点与数据路径加载失败')
    }
    throw cause
  } finally {
    if (panelMounted && generation === reloadGeneration) loading.value = false
  }
}

async function focus(): Promise<void> {
  await nextTick()
  panelRoot.value?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  panelRoot.value?.focus({ preventScroll: true })
}

async function checkProductDatabases():Promise<void>{
  const previous=productSite.value
  if(!previous?.canHealthCheck||busy.value||productHealthChecking.value||!productRuntimeReady.value)return
  const request=healthRead=new AbortController()
  productHealthChecking.value=true
  const currentRequest=()=>{
    const binding=getRuntimeConfig().integerPersistentReadOnly
    return panelMounted&&healthRead===request&&!request.signal.aborted&&productRuntimeReady.value
      &&binding?.siteId===previous.siteId&&binding.launchId===previous.launchId
  }
  try{
    if(!await confirmAction({type:'WARNING',title:'检查当前局点数据库',message:'确认已停止并排空当前局点所有采集任务？',
    detail:'仅检查四库 SQLite 结构与本地外键，不检查 Raw 或历史数据的完整性。不自动停止采集、不修复或删除数据。大库可能超时。',
    confirmText:'开始只读检查'}))return
    if(!currentRequest()||busy.value)return
    productHealth.value=undefined
    const result=await checkIntegerSiteDatabaseHealth(previous.siteId,previous.launchId,request.signal)
    if(!currentRequest())return
    if(identity(result.site_id)!==previous.siteId||result.launch_id!==previous.launchId||
      result.scope!=='SQLITE_STRUCTURE_AND_LOCAL_FOREIGN_KEYS_ONLY'||!Array.isArray(result.databases)||
      result.databases.map(row=>row.domain).join(',')!=='static,dynamic,tasks,history'||
      !Number.isFinite(Date.parse(result.checked_at))||
      (result.volume!==null&&(!result.volume||!Number.isSafeInteger(result.volume.total_bytes)||!Number.isSafeInteger(result.volume.free_bytes)||result.volume.total_bytes<=0||result.volume.free_bytes<0||result.volume.free_bytes>result.volume.total_bytes))||
      result.databases.some(row=>!Number.isSafeInteger(row.bytes)||row.bytes<=0||!['OK','ISSUES','TIMEOUT','UNCONFIRMED'].includes(row.status)))
      throw new Error('健康检查回执未确认')
    productHealth.value=result
  }catch{
    if(currentRequest())
      ElMessage.warning('数据库检查未确认，请先停止并排空采集，再重新检查；未修改数据。')
  }finally{
    if(healthRead===request){
      healthRead=undefined
      productHealthChecking.value=false
    }
  }
}
const healthStatusLabels={OK:'结构与本地外键正常',ISSUES:'发现结构或外键问题（未修复）',TIMEOUT:'检查超时（未验收）',UNCONFIRMED:'检查未确认'}
const healthDomainLabels={static:'Static 静态库',dynamic:'Dynamic 动态库',tasks:'Tasks 任务库',history:'History 历史库'}
const productHealthBytes=computed(()=>productHealth.value?.databases.reduce((sum,row)=>sum+row.bytes,0)??0)
async function copyStoppedCopyVerification():Promise<void>{
  const site=productSite.value,current=getRuntimeConfig().integerPersistentReadOnly
  if(!site?.copyReadonly||!site.copyVerification||!productRuntimeReady.value||getPlatformRuntimeStatus().state!=='ready'
    ||current?.siteId!==site.siteId||current.launchId!==site.launchId)return
  const text=JSON.stringify({kind:'netconsole-v2-copy-verification-report',schema:1,site_name:site.displayName,
    ...site.copyVerification,note:'副本成功打开时按独立源清单逐文件核验，属于只读副本文件完整性证据；不是对原采集电脑或全部业务采集完整性的重新验收。'},null,2)
  try{
    const result=await getPlatformAdapter().writeClipboardText(text)
    if(productSite.value!==site)return
    if(result.success)ElMessage.success('已复制整站副本核验摘要。')
    else ElMessage.warning('复制摘要失败。')
  }catch{if(productSite.value===site)ElMessage.warning('复制摘要失败。')}
}
async function copyProductHealth():Promise<void>{
  const report=productHealth.value,site=productSite.value
  const current=getRuntimeConfig().integerPersistentReadOnly
  if(!report||!site||!productRuntimeReady.value||busy.value||productHealthChecking.value||current?.siteId!==site.siteId||current.launchId!==site.launchId||
    identity(report.site_id)!==site.siteId||report.launch_id!==site.launchId)return
  const text=JSON.stringify({kind:'netconsole-v2-site-health-report',schema:1,site_name:site.displayName,
    checked_at:report.checked_at,scope:report.scope,database_main_file_bytes:productHealthBytes.value,
    databases:report.databases,volume:report.volume,
    note:'四库主文件大小，不含 WAL/SHM、Raw、History归档及其他文件。卷容量与剩余属于整个磁盘，不是局点总占用。仅 SQLite 结构与本地外键检查，不代表整站历史完整，也未修复数据。'},null,2)
  try{
    const result=await getPlatformAdapter().writeClipboardText(text)
    if(result.success)ElMessage.success('已复制检查报告，可粘贴保存。')
    else ElMessage.warning('复制报告失败。')
  }catch{ElMessage.warning('复制报告失败。')}
}


async function renameProductSite():Promise<void>{
  const previous=productSite.value
  if(!previous?.canRename||busy.value||productHealthChecking.value||!productRuntimeReady.value)return
  const displayName=(await prompt('请输入新的局点显示名称','重命名 V2 局点',previous.displayName))?.trim()
  if(!displayName||displayName===previous.displayName)return
  if(!await confirmAction({type:'WARNING',title:'重命名 V2 局点',
    message:`将「${previous.displayName}」重命名为「${displayName}」？`,
    detail:'仅修改显示名称，不修改局点编号、线路组织、数据目录、历史数据或现场设备。',confirmText:'确认改名'}))return
  const binding=getRuntimeConfig().integerPersistentReadOnly
  if(!productRuntimeReady.value||binding?.siteId!==previous.siteId||binding.launchId!==previous.launchId)return
  busy.value=true
  try{
    const result=await renameIntegerProductSite(previous.siteId,previous.launchId,previous.displayName,displayName)
    if(identity(result.site_id)!==previous.siteId||result.launch_id!==previous.launchId||result.display_name!==displayName)
      throw new Error('局点改名回执未确认')
    const current=getRuntimeConfig().integerPersistentReadOnly
    if(current?.siteId===previous.siteId&&current.launchId===previous.launchId&&productRuntimeReady.value){
      await reloadProductSite()
      await refreshSiteContext()
      ElMessage.success('局点名称已更新。')
    }
  }catch(cause){
    const note=apiErrorDetail(cause).originalMessage
    ElMessage.warning(note.includes('name already')?'此局点名称已存在。':'局点名称更新未确认，请先刷新核对当前资料。')
  }finally{busy.value=false}
}

async function newProductSite(): Promise<void> {
  const previous=productSite.value
  if (!previous?.canCreate || busy.value || productHealthChecking.value || !productRuntimeReady.value) return
  const displayName=(await prompt('请输入新局点/线路名称','新建 V2 局点'))?.trim()
  if (!displayName) return
  if (!await confirmAction({type:'WARNING',title:'新建 V2 局点',message:`创建独立局点「${displayName}」？`,
    detail:'将自动分配不可复用的整数编号并建立独立业务数据库，不修改任何已有局点。创建后重启软件即可切换。',
    confirmText:'确认创建'})) return
  const binding=getRuntimeConfig().integerPersistentReadOnly
  if (!productRuntimeReady.value || binding?.siteId!==previous.siteId || binding.launchId!==previous.launchId) return
  busy.value=true
  try {
    const result=await createIntegerProductSite(previous.siteId,previous.launchId,displayName)
    if (identity(result.site_id)!==previous.siteId || result.launch_id!==previous.launchId ||
        identity(result.created_site_id)===previous.siteId || !identity(result.created_site_id) ||
        result.restart_required!==true) throw new Error('新局点创建回执未确认')
    const current=getRuntimeConfig().integerPersistentReadOnly
    if (current?.siteId===previous.siteId && current.launchId===previous.launchId)
      ElMessage.success('新局点已登记并核验，请正常退出并重启 NetConsole 后从局点菜单选择。')
  } catch (cause) {
    const note=apiErrorDetail(cause).originalMessage
    ElMessage.warning(note.includes('roster limit') ? '当前最多支持一个主局点及八个附加局点，未创建。'
      : note.includes('name already') || note.includes('name was already') ? '该局点名称已存在或已创建，请重启核对。'
      : '新局点创建未确认，请保留现有数据并核对局点，不要直接重复提交。')
  } finally {busy.value=false}
}

async function newSite(): Promise<void> {
  const displayName = await prompt('请输入局点显示名称', '新建局点')
  if (!displayName) return
  const siteId = await prompt('请输入局点标识（小写字母、数字、-、_）', '新建局点')
  if (!siteId) return
  busy.value = true
  try {
    await createSite({ site_id: siteId, display_name: displayName })
    await reload()
    await getPlatformAdapter().refreshSiteContext()
    ElMessage.success('局点已创建')
  }
  catch (cause) { showError(cause, '局点创建失败') }
  finally { busy.value = false }
}

async function switchSite(site: SiteRecord, options: { confirm?: boolean; allowBusy?: boolean } = {}): Promise<boolean> {
  if ((busy.value && !options.allowBusy) || site.active) return false
  const ownsBusyState = !busy.value
  if (ownsBusyState) busy.value = true
  error.value = ''
  blockingTasks.value = []
  let completed = false
  try {
    const result = await coordinateSiteSwitch(
      { siteId: site.site_id, displayName: site.display_name },
      {
        isBlocked: () => Boolean(props.switchBlocked),
        confirm: options.confirm === false
          ? async () => true
          : (target) => confirmAction({
            type: 'WARNING',
            title: '切换当前局点',
            message: `切换到“${target.displayName}”？目标局点将在后台就绪后自动接管。`,
            confirmText: '确认切换局点',
          }),
        preflight: async (siteId) => { await preflightSiteActivation(siteId) },
        prepareWorkspace: (siteId, route) => workspace.prepareForSiteSwitch(siteId, route),
        activate: (siteId) => activateSite(siteId),
        restart: async (siteId) => {
          const restart = await getPlatformAdapter().restartBackend({ activeSiteId: siteId })
          if (!restart.success) throw new Error(restart.error || 'Backend 切换失败')
        },
        restoreWorkspace: async (checkpoint) => {
          await workspace.restoreAfterFailedSiteSwitch(
            checkpoint as ReturnType<typeof workspace.createSnapshot>,
          )
        },
        refreshCurrentContext: refreshSiteContext,
        refreshTraySiteState: async () => { await getPlatformAdapter().refreshSiteContext() },
        onSwitchingChanged: (switching) => getPlatformAdapter().reportSiteSwitchState(switching),
      },
    )
    if (result === 'blocked') {
      ElMessage.warning('请先保存或撤销当前系统设置，再切换局点')
    } else if (result === 'completed') {
      await reload({ reportError: false }).catch(() => undefined)
      ElMessage.success('局点已切换')
      completed = true
    }
  } catch (cause) {
    blockingTasks.value = blockingTasksFrom(cause)
    showError(cause, '局点切换失败')
  }
  finally {
    if (ownsBusyState) busy.value = false
  }
  return completed
}

async function requestSwitch(siteId: string): Promise<void> {
  if (productMode.value) return
  queuedTraySiteId = siteId
  if (traySwitchPromise) return traySwitchPromise
  const process = async (): Promise<void> => {
    while (queuedTraySiteId) {
      const nextSiteId = queuedTraySiteId
      queuedTraySiteId = ''
      await reload({ reportError: false })
      if (productMode.value) return
      const target = sites.value.find((site) => site.site_id === nextSiteId)
      if (!target) {
        ElMessage.error('目标局点已不存在或当前不可用')
        continue
      }
      await switchSite(target, { confirm: false })
    }
  }
  const currentPromise = process().finally(() => {
    if (traySwitchPromise === currentPromise) traySwitchPromise = undefined
    queuedTraySiteId = ''
    if (!productMode.value) getPlatformAdapter().reportSiteSwitchState(false)
  })
  traySwitchPromise = currentPromise
  return currentPromise
}

defineExpose({ reload, focus, requestSwitch })

async function auditSelectedSite(site: SiteRecord): Promise<void> {
  busy.value = true
  try {
    const task = await auditSite(site.site_id)
    await openTask(task.task_id)
    const completed = await waitForTask(task.task_id)
    if (completed !== 'COMPLETED') throw new Error(`审计任务状态：${completed}`)
    await reload()
    ElMessage.success('局点审计完成')
  } catch (cause) { showError(cause, '局点审计失败') }
  finally { busy.value = false }
}

async function showAudit(site: SiteRecord): Promise<void> {
  try {
    const audit = await getLatestSiteAudit(site.site_id)
    await ElMessageBox.alert([
      `分类：${classificationLabel(audit.classification)}`,
      `文件：${audit.file_count} 个，目录：${audit.directory_count} 个`,
      `任务：${audit.task_count}，原始日志：${audit.raw_log_count}`,
      `解析库：${audit.parsed_database_count}，报告：${audit.report_count}`,
      `唯一业务数据：${audit.unique_business_data ? '有' : '无'}`,
      `建议：${actionLabel(audit.recommended_action)}`,
    ].join('\n'), `${site.display_name} 审计清单`, { confirmButtonText: '关闭' })
  } catch (cause) { showError(cause, '审计清单读取失败') }
}

async function openRetention(site: SiteRecord): Promise<void> {
  retentionSite.value = site
  retentionReport.value = null
  retentionSelectedIds.value = []
  retentionDialogVisible.value = true
  retentionBusy.value = true
  try {
    retentionReport.value = await getLatestSiteRetention(site.site_id)
  } catch (cause) {
    if (!(cause instanceof ApiRequestError) || cause.code !== 'SITE_RETENTION_SCAN_NOT_FOUND') {
      showError(cause, '数据清理扫描读取失败')
    }
  } finally {
    retentionBusy.value = false
  }
}

async function runRetentionScan(options: { notify?: boolean } = {}): Promise<void> {
  const site = retentionSite.value
  if (!site) return
  retentionBusy.value = true
  try {
    const task = await scanSiteRetention(site.site_id)
    await openTask(task.task_id)
    const completed = await waitForTask(task.task_id)
    if (completed !== 'COMPLETED') throw new Error(`数据清理扫描任务状态：${completed}`)
    retentionReport.value = await getLatestSiteRetention(site.site_id)
    retentionSelectedIds.value = []
    if (options.notify !== false) ElMessage.success('可清理数据扫描完成')
  } catch (cause) {
    showError(cause, '可清理数据扫描失败')
  } finally {
    retentionBusy.value = false
  }
}

function updateRetentionSelection(candidate: SiteRetentionCandidate, selected: boolean): void {
  if (!candidate.safe) return
  const values = new Set(retentionSelectedIds.value)
  if (selected) values.add(candidate.candidate_id)
  else values.delete(candidate.candidate_id)
  retentionSelectedIds.value = [...values]
}

function selectAllSafeRetentionCandidates(): void {
  retentionSelectedIds.value = (retentionReport.value?.candidates || [])
    .filter((candidate) => candidate.safe)
    .map((candidate) => candidate.candidate_id)
}

async function executeRetention(): Promise<void> {
  const site = retentionSite.value
  const report = retentionReport.value
  const candidates = selectedRetentionCandidates.value
  if (!site || !report || !candidates.length) {
    ElMessage.warning('请先选择至少一项可安全清理的数据')
    return
  }
  const destructive = candidates.some((candidate) => ['delete', 'purge'].includes(candidate.recommended_action))
  const confirmed = await confirmAction({
    type: destructive ? 'DESTRUCTIVE' : 'WARNING',
    title: destructive ? '确认执行数据清理' : '确认压缩过期数据',
    message: `将处理 ${candidates.length} 项数据，预计释放 ${formatBytes(selectedRetentionBytes.value)}。执行前 Backend 会重新核验扫描令牌、数据库和归档证据。`,
    detail: candidates.map((candidate) => `${retentionActionLabel(candidate.recommended_action)}：${candidate.relative_path}`).join('\n'),
    notice: destructive ? '删除和任务历史清理不可撤销；数据库归档仍保留可校验 ZIP。' : '原始松散文件仅在完整会话包校验通过后移除。',
    ...(destructive ? {
      confirmationText: site.display_name,
      confirmationLabel: `输入“${site.display_name}”以确认`,
    } : {}),
    confirmText: destructive ? '确认执行清理' : '确认压缩',
    closeOnEscape: false,
  })
  if (!confirmed) return

  retentionBusy.value = true
  try {
    const task = await applySiteRetention(
      site.site_id,
      report.scan_token,
      candidates.map((candidate) => candidate.candidate_id),
    )
    await openTask(task.task_id)
    const completed = await waitForTask(task.task_id)
    if (completed !== 'COMPLETED') throw new Error(`数据清理任务状态：${completed}`)
    ElMessage.success('所选数据已处理，正在重新扫描')
    await runRetentionScan({ notify: false })
  } catch (cause) {
    showError(cause, '局点数据清理失败')
  } finally {
    retentionBusy.value = false
  }
}

async function cleanupSite(site: SiteRecord): Promise<void> {
  busy.value = true
  try {
    const plan = await prepareSiteCleanup(site.site_id)
    if (!plan.can_delete) {
      ElMessage.warning(plan.blocking_reasons.length ? `不能清理：${plan.blocking_reasons.join('、')}` : '当前局点不能安全清理')
      return
    }
    const confirmed = await confirmAction({ type: 'DANGER', title: '安全清理局点', message: `“${site.display_name}”将从 Registry 注销并移入可恢复回收区，不会永久删除。`, confirmText: '移入回收区' })
    if (!confirmed) return
    const task = await applySiteCleanup(site.site_id, plan.cleanup_token)
    await openTask(task.task_id)
    const completed = await waitForTask(task.task_id)
    if (completed !== 'COMPLETED') throw new Error(`清理任务状态：${completed}`)
    await reload()
    await getPlatformAdapter().refreshSiteContext()
    ElMessage.success('局点已移入可恢复回收区')
  } catch (cause) { showError(cause, '局点安全清理失败') }
  finally { busy.value = false }
}

async function rebuildDemo(site: SiteRecord): Promise<void> {
  if (site.active) { ElMessage.warning('请先切换到正式局点，再重建演示局点'); return }
  const confirmed = await confirmAction({ type: 'WARNING', title: '重建演示局点', message: '旧 Demo 将先完整移入回收区，再生成当前 Schema 的小型演示数据。', confirmText: '确认重建' })
  if (!confirmed) return
  busy.value = true
  try {
    const task = await rebuildDemoSite(false)
    await openTask(task.task_id)
    const completed = await waitForTask(task.task_id)
    if (completed !== 'COMPLETED') throw new Error(`Demo 重建任务状态：${completed}`)
    await reload()
    await getPlatformAdapter().refreshSiteContext()
    ElMessage.success('演示局点已重建')
  } catch (cause) { showError(cause, '演示局点重建失败') }
  finally { busy.value = false }
}

function openSiteEditor(site: SiteRecord, mode: 'full' | 'rename'): void {
  editingSite.value = site
  editMode.value = mode
  editForm.value = {
    display_name: String(site.display_name || ''),
    line_name: siteInfoText(site.line_name),
    project_type: siteInfoText(site.project_type),
  }
  editDialogVisible.value = true
}

async function saveSiteInfo(): Promise<void> {
  const site = editingSite.value
  if (!site) return
  const displayName = editForm.value.display_name.trim()
  const lineName = editForm.value.line_name.trim()
  const projectType = editForm.value.project_type.trim()
  if (!displayName) {
    ElMessage.warning('局点名称不能为空')
    return
  }
  if (displayName.length > 64) {
    ElMessage.warning('局点名称不能超过 64 个字符')
    return
  }
  if ([displayName, lineName, projectType].some((value) => /[\u0000-\u001f\u007f]/.test(value))) {
    ElMessage.warning('局点信息不能包含控制字符')
    return
  }
  busy.value = true
  try {
    const updated = await updateSite(site.site_id, {
      display_name: displayName,
      line_name: lineName || null,
      project_type: projectType || null,
    })
    editDialogVisible.value = false
    await reload()
    await getPlatformAdapter().refreshSiteContext()
    if (site.active) {
      const currentContext = getSiteContextSnapshot()
      notifySiteContextChanged({
        ...updated,
        ...(currentContext?.revision ? { revision: currentContext.revision } : {}),
      })
    }
    ElMessage.success(editMode.value === 'rename' ? '局点已重命名' : '局点信息已保存')
  } catch (cause) {
    showError(cause, '局点信息保存失败')
  } finally {
    busy.value = false
  }
}

async function deleteSite(site: SiteRecord): Promise<void> {
  if (site.active) {
    ElMessage.warning('当前局点不可删除，请先切换到其他局点。')
    return
  }
  if (site.classification === 'empty_shell') {
    ElMessage.warning('空壳局点请使用“清理空壳局点”')
    return
  }
  const confirmed = await confirmAction({
    type: 'DESTRUCTIVE',
    title: '删除局点',
    message: `确认将“${site.display_name}”移入数据根 .trash 目录？`,
    detail: [
      `局点 ID：${site.site_id}`,
      `数据目录：${site.path || '不可用'}`,
      `数据大小：${formatBytes(site.size_bytes)}`,
      '删除后原目录会从局点清单移除，但数据仍保留在 .trash 中。',
    ].join('\n'),
    notice: '请输入完整局点名称。当前操作不会递归永久删除原始数据。',
    confirmationText: site.display_name,
    confirmationLabel: `输入“${site.display_name}”以确认`,
    confirmText: '移入 .trash',
    closeOnEscape: false,
  })
  if (!confirmed) return
  busy.value = true
  try {
    await trashSite(site.site_id, site.display_name)
    await reload()
    await getPlatformAdapter().refreshSiteContext()
    notifySiteContextChanged()
    ElMessage.success('局点已移入 .trash')
  } catch (cause) {
    blockingTasks.value = blockingTasksFrom(cause)
    showError(cause, '局点删除失败')
  } finally {
    busy.value = false
  }
}

async function handleSiteAction(site: SiteRecord, command: unknown): Promise<void> {
  switch (String(command)) {
    case 'edit': openSiteEditor(site, 'full'); break
    case 'rename': openSiteEditor(site, 'rename'); break
    case 'open': await openSiteDirectory(site); break
    case 'migrate': await moveSite(site); break
    case 'cleanup': await cleanupSite(site); break
    case 'rebuild-demo': await rebuildDemo(site); break
    case 'delete': await deleteSite(site); break
  }
}

async function exportCurrent(packageType: SitePackageType): Promise<void> {
  if (isSiteContextSwitching()) {
    ElMessage.warning('局点切换完成前不能导出当前局点')
    return
  }
  const activeContext = getSiteContextSnapshot()
  const activeRecord = sites.value.find((site) => site.active)
  const context = activeContext || (activeRecord
    ? { siteId: activeRecord.site_id, displayName: activeRecord.display_name, revision: '' }
    : null)
  if (!context) return

  busy.value = true
  try {
    if (packageType === 'full_migration') {
      ElMessage.warning('完整迁移包包含设备用户名和密码，且未加密，请仅保存到可信位置并妥善保管。')
    }
    const date = new Date().toISOString().slice(0, 10).replaceAll('-', '')
    const displayName = context.displayName || activeRecord?.display_name || context.siteId
    const names: Record<SitePackageType, string> = {
      full_migration: `${displayName}_完整迁移包_${date}.ncsite`,
      sanitized_share: `${displayName}_脱敏分享包_${date}.ncsite`,
      field_collection: `${displayName}_现场采集包_${date}.ncsite`,
      collection_return: `${displayName}_采集回传包_${date}.ncresult`,
      lightweight: `${displayName}_轻量包_${date}.zip`,
    }
    const selected = await getPlatformAdapter().selectSiteExportDestination(names[packageType])
    if (selected.cancelled || !selected.path) return

    const latestContext = getSiteContextSnapshot()
    const contextChanged = isSiteContextSwitching()
      || !latestContext
      || latestContext.siteId !== context.siteId
      || Boolean(context.revision && latestContext.revision && latestContext.revision !== context.revision)
    if (contextChanged) {
      ElMessage.warning('局点已发生变化，已取消本次导出，请重新导出当前局点')
      return
    }
    const preferences = packageType === 'lightweight' ? await collectTableColumnPreferences() : {}
    const task = await exportSite(context.siteId, selected.path, packageType, preferences)
    await openTask(task.task_id)
    ElMessage.success(`${packageTypeLabel(packageType)}导出任务已提交`)
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    showError(cause, '数据包导出失败')
  } finally { busy.value = false }
}

async function collectTableColumnPreferences(): Promise<Record<string, unknown>> {
  const result: Record<string, unknown> = {}
  for (const key of UI_PREFERENCE_KEYS) {
    if (!key.includes('.table.') && !key.startsWith('device-detail.') && key !== 'device-management.device-list') continue
    const preference = await loadUiPreference(key, null)
    if (preference !== null) result[key] = preference
  }
  if (typeof localStorage !== 'undefined') {
    for (let index = 0; index < localStorage.length; index += 1) {
      const key = localStorage.key(index)
      if (!key?.startsWith('netconsole.table-preferences.v2:')) continue
      const value = localStorage.getItem(key)
      if (value && value.length <= 16_384) {
        try { result[key] = JSON.parse(value) } catch { /* Skip invalid old preferences. */ }
      }
    }
  }
  return result
}

function isKnownUiPreferenceKey(key: string): boolean {
  return (UI_PREFERENCE_KEYS as readonly string[]).includes(key)
}

function isValidImportedTablePreference(value: unknown): boolean {
  if (!value || typeof value !== 'object') return false
  const candidate = value as { version?: unknown; order?: unknown; columns?: unknown }
  if (candidate.version !== 1 || !Array.isArray(candidate.order) || !Array.isArray(candidate.columns)) return false
  if (candidate.order.length > 256 || candidate.columns.length > 256) return false
  if (!candidate.order.every((item) => typeof item === 'string' && item.length > 0 && item.length <= 128)) return false
  return candidate.columns.every((item) => {
    if (!item || typeof item !== 'object') return false
    const column = item as { key?: unknown; width?: unknown; visible?: unknown; fixed?: unknown }
    return typeof column.key === 'string'
      && column.key.length > 0
      && column.key.length <= 128
      && (column.width === undefined || (typeof column.width === 'number' && Number.isFinite(column.width) && column.width > 0 && column.width <= 10_000))
      && (column.visible === undefined || typeof column.visible === 'boolean')
      && (column.fixed === undefined || column.fixed === false || column.fixed === 'left' || column.fixed === 'right')
  })
}

async function restoreImportedTablePreferences(preferences: Record<string, unknown> | undefined): Promise<void> {
  if (!preferences) return
  let restored = 0
  let skipped = 0
  for (const [key, value] of Object.entries(preferences)) {
    try {
      if (isKnownUiPreferenceKey(key)) {
        if (!isValidImportedTablePreference(value)) { skipped += 1; continue }
        await saveUiPreference(key as typeof UI_PREFERENCE_KEYS[number], value)
        restored += 1
        continue
      }
      if (key.startsWith('netconsole.table-preferences.v2:') && key.length <= 512 && isValidImportedTablePreference(value) && typeof localStorage !== 'undefined') {
        localStorage.setItem(key, JSON.stringify(value))
        restored += 1
      } else skipped += 1
    } catch {
      skipped += 1
    }
  }
  if (skipped) ElMessage.warning(siteStorageText('site_storage.import.table_preferences_partial', '局点数据已导入，但有 {count} 项列设置未恢复。', { count: skipped }))
  else if (restored) ElMessage.success(siteStorageText('site_storage.import.table_preferences_restored', '已恢复 {count} 项表格列设置。', { count: restored }))
}

async function exportSelectedLightweightBundle(): Promise<void> {
  const siteIds = [...selectedBundleSites.value]
  if (!siteIds.length) { ElMessage.warning(siteStorageText('site_storage.batch_export.select_warning', '请先勾选要批量导出的局点')); return }
  if (isSiteContextSwitching()) { ElMessage.warning(siteStorageText('site_storage.batch_export.wait_switch', '请等待局点切换完成')); return }
  busy.value = true
  try {
    await ElMessageBox.confirm(
      siteStorageText('site_storage.batch_export.confirm_message', '将所选 {count} 个局点的轻量包保存到一个 ZIP。设备账号、密码和连接参数会随包迁移。', { count: siteIds.length }),
      siteStorageText('site_storage.batch_export.confirm_title', '确认批量导出'),
      { type: 'warning', confirmButtonText: siteStorageText('site_storage.batch_export.confirm_button', '继续导出'), cancelButtonText: siteStorageText('site_storage.batch_export.cancel_button', '取消'), closeOnClickModal: false },
    )
    const selected = await getPlatformAdapter().selectSiteExportDestination(siteStorageText('site_storage.batch_export.filename', 'NetConsole_多局点轻量包_{date}.zip', { date: new Date().toISOString().slice(0, 10).replaceAll('-', '') }))
    if (selected.cancelled || !selected.path) return
    if (isSiteContextSwitching()) { ElMessage.warning(siteStorageText('site_storage.batch_export.context_changed', '局点已切换，请重新发起批量导出')); return }
    const preferences = await collectTableColumnPreferences()
    const task = await exportLightweightBundle(siteIds, selected.path, preferences)
    await openTask(task.task_id)
    ElMessage.success(siteStorageText('site_storage.batch_export.submitted', '多局点轻量包导出任务已提交'))
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    showError(cause, siteStorageText('site_storage.batch_export.failed', '多局点轻量包导出失败'))
  } finally { busy.value = false }
}

function toggleBundleSite(siteId: string, checked: boolean): void {
  const selected = new Set(selectedBundleSites.value)
  if (checked) selected.add(siteId)
  else selected.delete(siteId)
  selectedBundleSites.value = [...selected]
}

function recordImportInspection(inspected: SitePackageInspection): void {
  importInspection.value = inspected
  importRawOnly.value = false
  conflictChoices.value = Object.fromEntries(inspected.conflicts.map((item) => [item.conflict_id, { choice: 'local' as const, manualValue: '' }]))
}

function openVerifiedReturnImport(): void {
  if (busy.value || importDialogVisible.value || !root.value?.persistent) return
  verifiedReturnMode.value = true
  invalidateVerifiedReturn()
  importMode.value = 'merge'
  importTargetSiteId.value = ''
  importPackagePath.value = ''
  returnAuthorityInput.value = emptyReturnAuthority()
  importDialogVisible.value = true
}

async function chooseVerifiedReturnPackage(): Promise<void> {
  if (!verifiedReturnMode.value || !importDialogVisible.value || returnPicking.value || busy.value) return
  invalidateVerifiedReturn()
  importPackagePath.value = ''
  const generation = ++returnPickerGeneration
  returnPicking.value = true
  try {
    const selected = await getPlatformAdapter().selectSitePackage()
    if (!panelMounted || generation !== returnPickerGeneration || selected.cancelled || !selected.path) return
    if (!/\.ncresult$/i.test(selected.path)) {
      returnNotice.value = '请选择 .ncresult 采集回传包；普通迁移包或轻量包请使用“导入数据包”。'
      return
    }
    importPackagePath.value = selected.path
  } catch {
    if (panelMounted && generation === returnPickerGeneration) returnNotice.value = '无法选择回传包，请重试。'
  } finally {
    if (generation === returnPickerGeneration) returnPicking.value = false
  }
}

async function inspectVerifiedReturn(): Promise<void> {
  if (!verifiedReturnMode.value || !importDialogVisible.value || !returnReadyToInspect.value
      || busy.value || returnInspecting.value || returnPicking.value || !returnAuthority.value) return
  invalidateVerifiedReturn()
  const generation = returnInspectionGeneration
  const request: ReturnPreviewRequest = {
    path: importPackagePath.value,
    target: importTargetSiteId.value,
    authority: { ...returnAuthority.value },
  }
  const controller = new AbortController()
  returnAbort = controller
  returnInspecting.value = true
  const isCurrent = () => panelMounted && importDialogVisible.value && verifiedReturnMode.value
    && generation === returnInspectionGeneration && !controller.signal.aborted
  try {
    const inspected = await inspectSitePackage(request.path, request.target, request.authority, controller.signal)
    if (!isCurrent()) return
    if (inspected.package_type !== 'collection_return' || inspected.target_site_id !== request.target
        || inspected.site_identity_match !== true || inspected.site_uuid !== request.authority.site_uuid
        || !inspected.can_import) {
      returnNotice.value = 'Backend 未确认这份回传可导入所选局点。请复核登记信息并重新核验。'
      return
    }
    recordImportInspection(inspected)
    verifiedReturnPreview.value = request
  } catch (cause) {
    if (!isCurrent()) return
    returnNotice.value = cause instanceof ApiRequestError && cause.code === 'SITE_IMPORT_RETURN_AUTHORITY_MISMATCH'
      ? '回传包、目标局点或独立登记的信息不一致。请向发行方或采集方复核，不能跳过核验。'
      : '回传核验未完成。请检查所选文件和局点后重试；不会提交导入。'
  } finally {
    if (generation === returnInspectionGeneration) {
      returnAbort = undefined
      returnInspecting.value = false
    }
  }
}

async function importPackage(): Promise<void> {
  if (importDialogVisible.value || busy.value) return
  busy.value = true
  try {
    const selected = await getPlatformAdapter().selectSitePackage()
    if (!panelMounted || selected.cancelled || !selected.path) return
    const inspected: SitePackageInspection = await inspectSitePackage(selected.path)
    if (!panelMounted) return
    recordImportInspection(inspected)
    importPackagePath.value = selected.path
    importMode.value = inspected.package_type === 'collection_return' ? 'merge' : 'new'
    importSiteId.value = inspected.site_id
    importDisplayName.value = inspected.site_name
    importTargetSiteId.value = inspected.target_site_id || sites.value.find((site) => site.active)?.site_id || ''
    importDialogVisible.value = true
  } catch (cause) { showError(cause, '数据包预检失败') }
  finally { busy.value = false }
}

function lldpSkipReason(reason: SiteReturnLldpCounts['reason']): string {
  switch (reason) {
    case 'ambiguous_batch': return '采集时间或状态顺序无法核验'
    case 'existing_history': return '接收局点已有不等价的 LLDP 历史，不覆盖'
    case 'existing_ap': return '接收局点已有该 AP，不追加历史'
    case 'outside_supported_scope_or_evidence': return '超出受支持范围或缺少采集证据'
    case 'unverified_return': return '回传未通过独立校验'
    case 'raw_only': return '选择了仅导入原始采集数据'
    default: return '未提供跳过原因'
  }
}

function showReturnLldpReceipt(
  receipt: Awaited<ReturnType<typeof getSiteReturnImportReceipt>> | undefined, rawOnly: boolean,
): void {
  const result = receipt?.result
  const lldp = result?.lldp_history
  if (!lldp) {
    ElMessage.warning(rawOnly ? '原始采集数据导入任务完成；未合并 LLDP 历史。' : '回传导入任务完成；未获取到 LLDP 历史统计，请保留原回传包。')
  } else if (rawOnly) {
    ElMessage.success('原始采集数据导入任务完成；未合并 LLDP 历史。')
  } else if (lldp.skipped > 0) {
    const scope = result?.idempotent_replay ? '本次未重复写入，原导入有' : '回传导入任务完成；有'
    ElMessage.warning(`${scope} ${lldp.skipped} 条 LLDP 历史未合并（${lldpSkipReason(lldp.reason)}），请保留原回传包。`)
  } else if (result?.idempotent_replay) {
    ElMessage.success('同一回传包已处理，本次未重复写入。')
  } else if ((lldp.existing_raw_unverified ?? 0) > 0) {
    ElMessage.warning(`回传导入任务完成；已有 ${lldp.already_present} 条等价 LLDP 记录，其中 ${lldp.existing_raw_unverified} 条本次未核验原文。`)
  } else {
    ElMessage.success(`回传导入任务完成；本次新增 ${lldp.imported} 条 LLDP 历史，已有 ${lldp.already_present} 条等价记录。`)
  }
}

async function executeImport(): Promise<void> {
  const inspected = importInspection.value
  let engineeringPreviewToken = ''
  if (!inspected || !inspected.can_import || !importPackagePath.value || busy.value || importIdentityBlocked.value || structuredRecoveryBlocked.value) return
  const protectedReturn = verifiedReturnMode.value ? verifiedReturnPreview.value : null
  if (verifiedReturnMode.value && (!protectedReturn || !returnReadyToInspect.value || returnConfirming.value
      || returnPicking.value || returnInspecting.value || !importDialogVisible.value)) return
  const mode = importMode.value
  const confirmedRawOnly = protectedReturn ? importRawOnly.value : undefined
  if (protectedReturn) {
    const targetName = registeredReturnTarget.value?.display_name || protectedReturn.target
    const operation = confirmedRawOnly
      ? `仅导入原始采集数据到“${targetName}”，不合并设备资料或 LLDP 历史。`
      : `将回传合并到“${targetName}”。`
    returnConfirming.value = true
    try {
      const accepted = await confirmAction({
        type: 'WARNING',
        title: confirmedRawOnly ? '仅导入已核验的原始数据' : '导入已核验的现场回传',
        message: `${operation} 后端会重新核验原包和四项独立登记值，不会替换局点或切换当前局点。`,
        confirmText: confirmedRawOnly ? '确认仅导入原始数据' : '确认导入回传',
      })
      if (!accepted || !panelMounted || !importDialogVisible.value || !returnReadyToInspect.value
          || protectedReturn !== verifiedReturnPreview.value || busy.value || importIdentityBlocked.value || structuredRecoveryBlocked.value) return
      if (confirmedRawOnly !== importRawOnly.value) {
        ElMessage.warning('导入范围已更改，请重新确认。')
        return
      }
    } finally {
      returnConfirming.value = false
    }
  }
  if (mode === 'new' && (!importSiteId.value.trim() || !importDisplayName.value.trim())) {
    ElMessage.warning('请填写局点标识和显示名称')
    return
  }
  if (mode === 'replace' && !importTargetSiteId.value) {
    ElMessage.warning('请选择要替换的局点')
    return
  }
  if (engineeringTargetMerge.value) {
    if (!importTargetSiteId.value || engineeringChecking.value || engineeringInspection.value?.can_import === false) return
    const generation = engineeringGeneration
    const isCurrent = () => panelMounted && importDialogVisible.value && generation === engineeringGeneration
    const previousToken = engineeringInspection.value?.engineering_merge?.preview_token
    engineeringChecking.value = true
    engineeringInspection.value = null
    try {
      const current = await inspectSitePackage(importPackagePath.value, importTargetSiteId.value)
      if (!isCurrent()) return
      if (current.package_id !== inspected.package_id || current.site_uuid !== inspected.site_uuid
          || current.package_type !== inspected.package_type) {
        throw new Error('所选数据包已变化，请重新打开预检')
      }
      engineeringInspection.value = current
      const preview = current.engineering_merge
      if (!current.can_import || !preview?.preview_token || previousToken !== preview.preview_token) return
      const confirmed = await confirmAction({
        type: 'DANGER', title: '确认合并 AP 工程资料',
        message: `新增 ${preview.inserts} 条，更新 ${preview.updates} 条，新增文件 ${preview.new_files || 0} 个，待匹配设备 ${preview.unmatched_ap_refs.length} 台。`,
        confirmText: '确认合并',
      })
      if (!confirmed || !isCurrent() || busy.value) return
      engineeringPreviewToken = preview.preview_token
    } catch (cause) {
      if (isCurrent()) showError(cause, '工程迁移预览失败')
      return
    } finally {
      if (isCurrent()) engineeringChecking.value = false
    }
  } else if (mode === 'replace') {
    const target = sites.value.find((site) => site.site_id === importTargetSiteId.value)
    const confirmed = await confirmAction({ type: 'DANGER', title: '替换现有局点', message: `“${target?.display_name || importTargetSiteId.value}”将先创建完整备份，再由迁移包替换。`, confirmText: '确认替换局点' })
    if (!confirmed) return
  }
  const resolutions: SiteConflictResolution[] = inspected.conflicts.filter((item) => item.resolvable !== false).map((item) => {
    const selection = conflictChoices.value[item.conflict_id] || { choice: 'local' as const, manualValue: '' }
    return {
      conflict_id: item.conflict_id,
      choice: selection.choice,
      ...(selection.choice === 'manual' ? { manual_value: selection.manualValue } : {}),
    }
  })
  const submittedRawOnly = confirmedRawOnly ?? importRawOnly.value
  busy.value = true
  try {
    const task = await importSite(protectedReturn ? {
      package_path: protectedReturn.path,
      site_id: protectedReturn.target,
      return_authority: protectedReturn.authority,
      raw_only: submittedRawOnly,
      conflict_resolutions: resolutions,
    } : {
      package_path: importPackagePath.value,
      ...(mode === 'new' ? { site_id: importSiteId.value.trim(), display_name: importDisplayName.value.trim() } : {}),
      ...(mode === 'replace' ? { replace_site_id: importTargetSiteId.value, display_name: importDisplayName.value.trim(),
        ...(engineeringPreviewToken ? { engineering_preview_token: engineeringPreviewToken } : {}) } : {}),
      ...(mode === 'merge' ? { site_id: inspected.target_site_id || importTargetSiteId.value, raw_only: submittedRawOnly, conflict_resolutions: resolutions } : {}),
    })
    importDialogVisible.value = false
    await openTask(task.task_id)
    ElMessage.success('数据包导入任务已提交')
    const completed = await waitForTask(task.task_id)
    if (completed !== 'COMPLETED') throw new Error(`局点导入任务状态：${completed}`)
    let receipt: Awaited<ReturnType<typeof getSiteReturnImportReceipt>> | undefined
    if (inspected.package_type === 'collection_return') {
      // The completed import task belongs to the current context. Read its
      // receipt before a legacy unpinned import can switch to the target site.
      try { receipt = await getSiteReturnImportReceipt(task.task_id) }
      catch { /* Import is complete even when this optional receipt is unavailable. */ }
    }
    if (!protectedReturn) await restoreImportedTablePreferences(inspected.table_preferences)
    const importedSiteId = protectedReturn?.target || (mode === 'new'
      ? importSiteId.value.trim()
      : mode === 'replace'
        ? importTargetSiteId.value
        : inspected.target_site_id || importTargetSiteId.value)
    await reload({ reportError: false })
    const importedSite = sites.value.find((site) => site.site_id === importedSiteId)
    if (mode !== 'merge' && !importedSite) {
      throw new Error('导入已完成，但 Backend 尚未将新局点注册为可切换局点')
    }
    if (protectedReturn && !importedSite?.active) {
      await getPlatformAdapter().refreshSiteContext()
    } else if (importedSite && !importedSite.active) {
      if (!await switchSite(importedSite, { confirm: false, allowBusy: true })) {
        throw new Error('导入已完成，但当前局点切换失败')
      }
    } else {
      const currentContext = await refreshSiteContext()
      notifySiteContextChanged(currentContext)
      await getPlatformAdapter().refreshSiteContext()
    }
    if (inspected.package_type === 'collection_return') {
      showReturnLldpReceipt(receipt, submittedRawOnly)
      const ignored = receipt?.result?.deletion_requests_ignored
      if (typeof ignored === 'number' && Number.isSafeInteger(ignored) && ignored > 0) {
        const scope = receipt?.result?.idempotent_replay ? '原导入' : '本次回传'
        ElMessage.info(`${scope}忽略 ${ignored} 项删除标记或基线缺席记录；接收端未因这些项目删除数据。`)
      }
    } else ElMessage.success('局点数据包导入完成')
  } catch (cause) {
    if (protectedReturn && importDialogVisible.value && verifiedReturnMode.value) {
      invalidateVerifiedReturn('导入未获确认，请重新核验回传；不会改走未核验的导入。')
    }
    showError(cause, '数据包导入失败')
  }
  finally { if (panelMounted) busy.value = false }
}

async function restartApplication(): Promise<void> {
  if (busy.value || restartingApplication.value || !desktopOnly) return
  const confirmed = await confirmAction({
    type: 'WARNING',
    title: '重启软件',
    message: '确定要关闭并重新启动 NetConsole 吗？当前局点会在重启后恢复。',
    confirmText: '重启软件',
  })
  if (!confirmed) return
  restartingApplication.value = true
  try {
    const result = await getPlatformAdapter().restartApplication()
    if (!result.success) throw new Error(result.error || 'NetConsole 重启失败')
  } catch (cause) {
    restartingApplication.value = false
    showError(cause, 'NetConsole 重启失败')
  }
}

async function chooseRoot(): Promise<void> {
  const selected = await getPlatformAdapter().selectDataRootDirectory()
  if (selected.cancelled || !selected.path) return
  busy.value = true
  try { await validateDataRoot(selected.path); const task = await migrateDataRoot(selected.path); await openTask(task.task_id); const completed = await waitForTask(task.task_id); if (completed === 'COMPLETED') { const result = await getPlatformAdapter().restartBackend({ dataRoot: selected.path }); if (!result.success) throw new Error(result.error || 'Backend 重启失败'); ElMessage.success('数据根迁移并重启完成') } else if (completed) throw new Error(`迁移任务状态：${completed}`) }
  catch (cause) { showError(cause, '数据根迁移失败') }
  finally { busy.value = false }
}

async function verifyRoot(): Promise<void> {
  const selected = await getPlatformAdapter().selectDataRootDirectory()
  if (selected.cancelled || !selected.path) return
  busy.value = true
  try {
    const result = await validateDataRoot(selected.path)
    const free = result.free_bytes ?? result.disk?.free_bytes ?? 0
    const warning = result.disk?.warnings?.[0]
    ElMessage[warning ? 'warning' : 'success'](
      `${result.path} 可用，剩余空间 ${formatBytes(free)}${warning ? `；${warning}` : ''}`,
    )
  } catch (cause) { showError(cause, '数据根验证失败') }
  finally { busy.value = false }
}

async function moveSite(site: SiteRecord): Promise<void> {
  const selected = await getPlatformAdapter().selectDataRootDirectory()
  if (selected.cancelled || !selected.path) return
  busy.value = true
  try { const task = await migrateSite(site.site_id, selected.path); await openTask(task.task_id); ElMessage.success('局点迁移任务已提交') }
  catch (cause) { showError(cause, '局点迁移失败') }
  finally { busy.value = false }
}

async function restoreDefaultRoot(): Promise<void> {
  if (!root.value || root.value.data_root === root.value.default_data_root || !(await confirmAction({ type: 'DANGER', title: '恢复默认数据根', message: '迁移全部数据并恢复默认数据根？', confirmText: '确认迁移并恢复' }))) return
  busy.value = true
  try { const task = await migrateDataRoot(root.value.default_data_root); await openTask(task.task_id); const completed = await waitForTask(task.task_id); if (completed === 'COMPLETED') { const result = await getPlatformAdapter().restartBackend({ dataRoot: root.value.default_data_root }); if (!result.success) throw new Error(result.error || 'Backend 重启失败'); ElMessage.success('默认数据根已恢复') } else if (completed) throw new Error(`迁移任务状态：${completed}`) }
  catch (cause) { showError(cause, '恢复默认数据根失败') }
  finally { busy.value = false }
}

async function openSiteDirectory(site: SiteRecord): Promise<void> {
  if (!site.active) {
    ElMessage.warning('为避免开放任意路径，仅当前局点可直接打开目录')
    return
  }
  const result = await getPlatformAdapter().executeSettingsAction('open_current_site')
  if (!result.success) showError(new Error(result.error || '打开目录失败'), '打开目录失败')
}

async function openTask(taskId: string): Promise<void> {
  const result = await getPlatformAdapter().openTaskWindow({ taskId, module: 'logs' })
  if (!result.success && result.error) ElMessage.warning(result.error)
}

function blockingTasksFrom(cause: unknown): BlockingTask[] {
  if (!(cause instanceof ApiRequestError) || cause.code !== 'SITE_HAS_ACTIVE_TASKS') return []
  const tasks = cause.details.blocking_tasks
  if (!Array.isArray(tasks)) return []
  return tasks.flatMap((item) => {
    if (!item || typeof item !== 'object') return []
    const value = item as Record<string, unknown>
    const taskId = typeof value.task_id === 'string' ? value.task_id : ''
    if (!taskId) return []
    return [{
      task_id: taskId,
      task_type: typeof value.task_type === 'string' ? value.task_type : '',
      task_name: typeof value.task_name === 'string' ? value.task_name : taskId,
      status: typeof value.status === 'string' ? value.status : 'UNKNOWN',
      blocking_reason: typeof value.blocking_reason === 'string' ? value.blocking_reason : '任务仍在运行',
    }]
  })
}

async function waitForTask(taskId: string): Promise<string> {
  const deadline = Date.now() + 10 * 60_000
  while (Date.now() < deadline) {
    const task = await getTask(taskId)
    if (['COMPLETED', 'FAILED', 'CANCELLED'].includes(task.status)) return task.status
    await new Promise((resolve) => setTimeout(resolve, 750))
  }
  throw new Error('迁移任务等待超时，请在任务中心确认状态')
}

async function prompt(message: string, title: string, inputValue = ''): Promise<string> {
  try { const result = await ElMessageBox.prompt(message, title, { inputValue, inputPattern: /.+/, inputErrorMessage: '不能为空', confirmButtonText: '确定', cancelButtonText: '取消' }); return result.value.trim() }
  catch { return '' }
}

function showError(cause: unknown, fallback: string): void { error.value = cause instanceof Error && cause.message ? cause.message : fallback; ElMessage.error(error.value) }
function formatBytes(value: number): string { if (!Number.isFinite(value) || value <= 0) return '0 B'; const units = ['B', 'KB', 'MB', 'GB', 'TB']; const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1); return `${(value / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}` }
function classificationLabel(value: string): string { return ({ active_site: '当前正式局点', normal_site: '正式局点', managed_demo: '演示局点 · 可重建', legacy_demo: '旧版 Demo 待审计', legacy_valid: 'Legacy 待审计', legacy_alias: 'Legacy 别名', legacy_duplicate: 'Legacy 重复', orphan: '孤立目录', empty_shell: '疑似迁移残留', unknown: '未审计' } as Record<string, string>)[value] || value }
function actionLabel(value: string): string { return ({ audit_required: '需要审计', safe_delete_to_recycle: '可安全移入回收区', backup_then_rebuild: '备份后重建 Demo', keep_and_review: '保留并复核' } as Record<string, string>)[value] || value }
function retentionActionLabel(value: string): string { return ({ keep: '保留', archive: '压缩归档', delete: '删除', purge: '清理并压缩数据库' } as Record<string, string>)[value] || value }
function retentionStatusLabel(value: string): string { return ({ current_use: '当前使用', recent_rollback: '最近回滚', recent_stable: '最近稳定', historical_migration_version: '历史迁移版本', duplicate_backup: '重复备份', unknown_database: '未知数据库', recent_raw: '近期原始数据', archived_raw_copy: '归档副本已校验', protected_raw: '受保护原始数据', manual_retain: '人工保留', expired_task_events: '过期任务事件', within_retention: '保留期内' } as Record<string, string>)[value] || value }
function integrityLabel(value: SiteRecord['data_integrity']): string { return ({ ok: '正常', failed: '异常', unknown: '待审计' } as const)[value] || '待审计' }
function classificationTag(site: SiteRecord): 'success' | 'warning' | 'danger' | 'info' { const value = site.classification || 'unknown'; if (value === 'managed_demo') return 'success'; if (value === 'empty_shell') return 'danger'; if (value.startsWith('legacy')) return 'warning'; return 'info' }
function siteInfoText(value: string | null | undefined): string { return String(value || '').trim() }
function deleteDisabled(site: SiteRecord): boolean { return site.active || site.classification === 'empty_shell' || busy.value }
function deleteDisabledReason(site: SiteRecord): string {
  if (site.active) return '当前局点不可删除，请先切换到其他局点。'
  if (site.classification === 'empty_shell') return '空壳局点请使用“清理空壳局点”'
  return ''
}
function siteStorageText(key: string, fallback: string, replacements: Record<string, string | number> = {}): string {
  let value = t(key, fallback)
  for (const [placeholder, replacement] of Object.entries(replacements)) value = value.replace(`{${placeholder}}`, String(replacement))
  return value
}
function packageTypeLabel(value: SitePackageType): string { return ({ full_migration: '完整迁移包', sanitized_share: '脱敏分享包', field_collection: '现场采集包', collection_return: '采集回传包', lightweight: '轻量包' } as const)[value] }
function isSiteContextSwitching(): boolean { return String(siteContextState.value) === 'switching' }
function displayValue(value: unknown): string { if (value === null || value === undefined || value === '') return '空'; if (typeof value === 'object') return JSON.stringify(value); return String(value) }
</script>

<template>
  <section
    v-if="productMode"
    ref="panelRoot"
    id="site-storage-management"
    tabindex="-1"
    class="storage-panel"
    :class="{ 'storage-panel--focused': focused }"
    v-loading="loading"
  >
    <div class="panel-heading">
      <div><h2>局点与数据管理</h2><p v-if="productSite?.copyReadonly">当前打开独立整站只读副本。</p><p v-else>当前局点使用 V2 独立业务数据。</p></div>
      <div class="actions">
        <el-button v-if="productSite?.canHealthCheck" data-testid="check-product-databases" :loading="productHealthChecking" :disabled="busy || productHealthChecking || !productRuntimeReady" @click="checkProductDatabases">检查数据库</el-button>
        <el-button v-if="productSite?.canRename" data-testid="rename-product-site" :disabled="busy || productHealthChecking || !productRuntimeReady" @click="renameProductSite">重命名局点</el-button>
        <el-button v-if="productSite?.canCreate" data-testid="create-product-site" :disabled="busy || productHealthChecking || !productRuntimeReady" @click="newProductSite">新建局点</el-button>
        <el-button data-testid="refresh-product-site" :loading="loading" :disabled="!productRuntimeReady" @click="reloadProductSite">刷新当前局点</el-button>
      </div>
    </div>
    <el-alert v-if="!productRuntimeReady" title="当前局点正在切换或后端尚未就绪，暂不可读取。" type="info" :closable="false" />
    <el-alert v-else-if="error" :title="error" type="error" :closable="false" />
    <div v-if="productSite" class="site-list" style="margin-top:16px">
      <article class="site-item active">
        <div class="site-content">
          <div class="site-main">
            <strong>{{ productSite.displayName }}</strong>
            <el-tag v-if="productSite.copyReadonly" type="info">独立只读副本</el-tag>
            <el-tag v-else type="success">当前</el-tag>
          </div>
          <div class="site-facts"><span>已读取当前局点基础资料</span></div>
        </div>
      </article>
    </div>
    <section v-if="productSite?.copyReadonly" class="site-facts" data-testid="stopped-copy-verification">
      <p>已独立只读打开；不可启动采集、修改基础资料或覆盖原局点。</p>
      <template v-if="productSite.copyVerification">
        <p>打开时已按独立源清单逐文件核验。</p>
        <p>源清单 SHA-256：<code style="overflow-wrap:anywhere">{{productSite.copyVerification.manifest_sha256}}</code></p>
        <p>已核验 {{productSite.copyVerification.file_count}} 个文件、{{productSite.copyVerification.directory_count}} 个目录，共 {{formatBytes(productSite.copyVerification.total_bytes)}}（{{productSite.copyVerification.total_bytes}} 字节）。</p>
        <p>以上为清单文件完整性，不代表全部业务采集事实完整，也未重新核验原电脑。</p>
        <el-button data-testid="copy-stopped-copy-verification" :disabled="!productRuntimeReady" @click="copyStoppedCopyVerification">复制核验摘要</el-button>
      </template>
      <p v-else>当前副本核验摘要未能确认；不会用普通局点数据替代，请刷新。</p>
      <p>可在设备管理、历史回放等已开放只读工作区核对具体业务数据。若窗口“文件”菜单提供返回原局点操作，请由该菜单关闭副本并独立核验原局点。</p>
    </section>
    <el-alert
      v-else
      title="切换已登记局点，请使用窗口顶部“局点”菜单。"
      description="菜单由程序核验可用局点，切换后重新打开对应业务数据。当前页仅显示已核验的当前局点。"
      type="info" :closable="false" show-icon style="margin-top:16px"
    />
    <section v-if="productHealth" class="site-facts" data-testid="product-db-health">
      <p>仅限 SQLite 结构及本地外键；不是 Raw 或整站历史完整性验收。</p>
      <p>检查时间：{{ new Date(productHealth.checked_at).toLocaleString() }}</p>
      <p>四库主文件合计：{{ formatBytes(productHealthBytes) }}（不含 WAL/SHM、Raw 与归档）</p>
      <p v-if="productHealth.volume">数据所在卷：剩余 {{ formatBytes(productHealth.volume.free_bytes) }} / 总容量 {{ formatBytes(productHealth.volume.total_bytes) }}（整个卷，不是局点总占用）</p>
      <p v-else>数据所在卷容量未确认</p>
      <p v-for="row in productHealth.databases" :key="row.domain">{{ healthDomainLabels[row.domain] }} · {{ formatBytes(row.bytes) }} · {{ healthStatusLabels[row.status] }}</p>
      <el-button data-testid="copy-product-db-health" :disabled="busy || productHealthChecking || !productRuntimeReady" @click="copyProductHealth">复制检查报告</el-button>
    </section>
    <p v-if="!productSite?.copyReadonly" class="product-storage-note">基础资料导入、导出及停止后复制整站 Data，请使用窗口顶部“文件”菜单中已开放的操作。</p>
  </section>
  <section
    v-else-if="desktopOnly"
    ref="panelRoot"
    id="site-storage-management"
    tabindex="-1"
    class="storage-panel"
    :class="{ 'storage-panel--focused': focused }"
    v-loading="loading"
  >
    <div class="panel-heading">
      <div><h2>局点与数据管理</h2><p>局点切换、迁移和数据包合并都经过 Backend 校验与 Task Center。</p></div>
      <div v-if="root?.persistent !== false" class="actions">
        <el-button data-testid="create-site" :loading="busy" @click="newSite">新建局点</el-button>
        <el-button data-testid="import-site" :loading="busy" @click="importPackage">导入数据包</el-button>
        <el-button v-if="root?.persistent" data-testid="open-verified-return" :disabled="busy || isSiteContextSwitching()" @click="openVerifiedReturnImport">核验现场回传</el-button>
        <el-button :disabled="busy" @click="openTerminalMigration">局点终端配置</el-button>
        <el-button data-testid="export-sites-batch" :loading="busy" :disabled="busy || !selectedBundleSites.length" @click="exportSelectedLightweightBundle">{{ siteStorageText('site_storage.batch_export.button', '批量导出轻量包（{count}）', { count: selectedBundleSites.length }) }}</el-button>
        <el-button
          v-if="desktopOnly"
          data-testid="restart-application"
          :loading="restartingApplication"
          :disabled="busy || restartingApplication"
          title="关闭并重新启动 NetConsole，用于运行时状态异常或局点切换无法恢复时。"
          @click="restartApplication"
        >重启软件</el-button>
        <el-dropdown :disabled="busy" trigger="click" @command="exportCurrent">
          <el-button data-testid="export-site" type="primary" :loading="busy">
            导出当前局点
            <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="full_migration">导出完整迁移包</el-dropdown-item>
              <el-dropdown-item command="sanitized_share">导出脱敏分享包</el-dropdown-item>
              <el-dropdown-item command="field_collection">导出现场采集包</el-dropdown-item>
              <el-dropdown-item command="collection_return">导出采集回传包</el-dropdown-item>
              <el-dropdown-item command="lightweight" divided>导出轻量包</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>
    <el-alert v-if="root?.persistent === false" data-testid="isolated-storage-alert" title="隔离测试模式：当前数据将在退出后删除，不会写入正式 NetConsole 数据。" type="warning" :closable="false" show-icon />
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-if="blockingTasks.length" data-testid="site-blocking-tasks" class="blocking-tasks">
      <div v-for="task in blockingTasks" :key="task.task_id" class="blocking-task">
        <div>
          <strong>{{ task.task_name || task.task_type }}</strong>
          <el-tag size="small" type="warning">{{ task.status }}</el-tag>
          <code>{{ task.task_id }}</code>
          <p>{{ task.blocking_reason }}</p>
        </div>
        <el-button size="small" @click="openTask(task.task_id)">打开任务中心</el-button>
      </div>
    </div>
    <div v-if="root" class="root-summary">
      <span>{{ root.persistent ? '全局数据根' : '临时测试数据根' }}</span>
      <code :title="root.persistent ? root.data_root : undefined">{{ root.data_root }}</code>
      <span>{{ root.site_count }} 个局点</span>
      <template v-if="root.persistent">
        <span>磁盘：{{ root.disk?.drive_root || '未知' }}（{{ root.disk?.drive_type || '未知' }}）</span>
        <span>剩余：{{ formatBytes(root.disk?.free_bytes || 0) }}</span>
        <span>推荐：<code>{{ root.recommended_data_root }}</code></span>
        <el-button data-testid="verify-data-root" size="small" :disabled="busy" @click="verifyRoot">验证目录</el-button>
        <el-button data-testid="migrate-data-root" size="small" :disabled="busy" @click="chooseRoot">选择并迁移</el-button>
        <el-button data-testid="restore-data-root" size="small" :disabled="root.data_root === root.default_data_root || busy" @click="restoreDefaultRoot">恢复默认路径</el-button>
      </template>
    </div>
    <el-alert v-if="root?.persistent && root.disk?.is_system_drive" type="info" :closable="false" show-icon title="建议将 NetConsole 业务数据存放在非系统盘，以降低系统重装或系统盘空间不足造成的数据风险。继续使用 C 盘不会影响软件正常运行。" />
    <el-alert v-if="root?.persistent && root.disk?.warnings?.length" type="warning" :closable="false" show-icon :title="root.disk.warnings.join('；')" />
    <div v-if="root?.persistent" class="site-batch-toolbar">
      <el-checkbox :model-value="sites.length > 0 && selectedBundleSites.length === sites.length" :indeterminate="selectedBundleSites.length > 0 && selectedBundleSites.length < sites.length" :disabled="busy" @change="(checked: boolean) => { selectedBundleSites = checked ? sites.map((site) => site.site_id) : [] }">{{ siteStorageText('site_storage.batch_export.select_all', '选择全部局点') }}</el-checkbox>
      <span>{{ siteStorageText('site_storage.batch_export.instructions', '勾选要打包的局点，再点击“批量导出轻量包”') }}</span>
    </div>
    <div class="site-list">
      <article v-for="site in sites" :key="site.site_id" class="site-item" :class="{ active: site.active }">
        <el-checkbox v-if="root?.persistent" :model-value="selectedBundleSites.includes(site.site_id)" :disabled="busy" :aria-label="siteStorageText('site_storage.batch_export.site_aria', '选择局点 {name}', { name: site.display_name })" @change="(checked: boolean) => toggleBundleSite(site.site_id, checked)" />
        <div class="site-content">
          <div class="site-main">
            <strong>{{ site.display_name }}</strong>
            <el-tag v-if="site.active" type="success">当前</el-tag>
            <el-tag size="small" :type="classificationTag(site)">{{ classificationLabel(site.classification || 'unknown') }}</el-tag>
          </div>
          <div class="site-info-tags">
            <el-tag v-if="siteInfoText(site.line_name)" size="small" effect="plain">线路：{{ siteInfoText(site.line_name) }}</el-tag>
            <el-tag v-else size="small" type="warning" effect="plain">线路未填写</el-tag>
            <el-tag v-if="siteInfoText(site.project_type)" size="small" effect="plain">项目类型：{{ siteInfoText(site.project_type) }}</el-tag>
            <el-tag v-else size="small" type="warning" effect="plain">项目类型未填写</el-tag>
          </div>
          <div class="site-facts"><code>{{ site.site_id }}</code><span>{{ formatBytes(site.size_bytes) }}</span><span>完整性：{{ integrityLabel(site.data_integrity) }}</span></div>
        </div>
        <div v-if="root?.persistent" class="site-actions">
          <el-button :data-testid="`audit-site-${site.site_id}`" size="small" :disabled="busy" @click="auditSelectedSite(site)">审计</el-button>
          <el-button v-if="site.audited_at" :data-testid="`show-audit-${site.site_id}`" size="small" :disabled="busy" @click="showAudit(site)">查看清单</el-button>
          <el-button :data-testid="`retention-site-${site.site_id}`" size="small" :disabled="busy" @click="openRetention(site)">数据清理</el-button>
          <el-button :data-testid="`switch-site-${site.site_id}`" size="small" :disabled="site.active || busy" @click="switchSite(site)">{{ site.active ? '当前局点' : '切换' }}</el-button>
          <el-dropdown :disabled="busy" trigger="click" @command="handleSiteAction(site, $event)">
            <el-button :data-testid="`more-site-${site.site_id}`" size="small" :disabled="busy">
              更多<el-icon class="el-icon--right"><MoreFilled /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="edit">编辑局点信息</el-dropdown-item>
                <el-dropdown-item command="rename">重命名</el-dropdown-item>
                <el-dropdown-item command="open" :disabled="!site.active">打开目录</el-dropdown-item>
                <el-dropdown-item command="migrate">迁移局点</el-dropdown-item>
                <el-dropdown-item v-if="site.classification === 'empty_shell'" command="cleanup" divided :disabled="site.active" :data-testid="`cleanup-site-${site.site_id}`">清理空壳局点</el-dropdown-item>
                <el-dropdown-item v-if="site.site_kind === 'demo'" command="rebuild-demo" divided :disabled="site.active" :data-testid="`rebuild-demo-${site.site_id}`">重建 Demo</el-dropdown-item>
                <el-dropdown-item command="delete" divided class="danger-menu-item" style="color:var(--el-color-danger)" :disabled="deleteDisabled(site)" :title="deleteDisabledReason(site)" :data-testid="`delete-site-${site.site_id}`">删除局点</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </article>
    </div>
    <el-dialog v-if="retentionDialogVisible" v-model="retentionDialogVisible" class="site-retention-dialog" width="min(1120px, 96vw)" :close-on-click-modal="false" :close-on-press-escape="!retentionBusy" :show-close="!retentionBusy" title="数据清理">
      <div v-loading="retentionBusy" class="retention-content" data-testid="retention-dialog">
        <div class="retention-heading">
          <div>
            <strong>{{ retentionSite?.display_name }}</strong>
            <code>{{ retentionSite?.site_id }}</code>
          </div>
          <div class="retention-actions">
            <el-button size="small" :disabled="retentionBusy" data-testid="retention-scan" @click="runRetentionScan()">扫描可清理数据</el-button>
            <el-button v-if="retentionReport" size="small" :disabled="retentionBusy || !retentionReport.summary.actionable_count" @click="selectAllSafeRetentionCandidates">全选可安全处理项</el-button>
          </div>
        </div>

        <template v-if="retentionReport">
          <div class="retention-summary" data-testid="retention-summary">
            <span><small>当前总占用</small><strong>{{ formatBytes(retentionReport.summary.total_bytes) }}</strong></span>
            <span><small>当前数据库</small><strong>{{ formatBytes(retentionReport.summary.current_database_bytes) }}</strong></span>
            <span><small>原始抓包/日志</small><strong>{{ formatBytes(retentionReport.summary.raw_bytes) }}</strong></span>
            <span><small>解析数据</small><strong>{{ formatBytes(retentionReport.summary.parsed_bytes) }}</strong></span>
            <span><small>历史备份</small><strong>{{ formatBytes(retentionReport.summary.backup_bytes) }}</strong></span>
            <span><small>可安全清理</small><strong>{{ formatBytes(retentionReport.summary.safe_cleanup_bytes) }}</strong></span>
            <span><small>可压缩空间</small><strong>{{ formatBytes(retentionReport.summary.compressible_bytes) }}</strong></span>
          </div>
          <div class="retention-meta">
            <span>扫描时间：{{ retentionReport.generated_at }}</span>
            <span>可处理 {{ retentionReport.summary.actionable_count }} 项</span>
            <span>已选 {{ selectedRetentionCandidates.length }} 项 / 预计释放 {{ formatBytes(selectedRetentionBytes) }}</span>
          </div>

          <section v-for="group in retentionGroups" :key="group.key" class="retention-group" :data-testid="`retention-group-${group.key}`">
            <div class="retention-group-heading">
              <h3>{{ group.title }}</h3>
              <span>{{ group.candidates.length }} 项</span>
            </div>
            <div v-if="group.candidates.length" class="retention-list">
              <label v-for="candidate in group.candidates" :key="candidate.candidate_id" class="retention-row" :class="{ blocked: !candidate.safe }">
                <el-checkbox
                  :model-value="retentionSelectedIds.includes(candidate.candidate_id)"
                  :disabled="!candidate.safe || retentionBusy"
                  :aria-label="candidate.display_name"
                  :data-testid="`retention-candidate-${candidate.candidate_id}`"
                  @change="updateRetentionSelection(candidate, Boolean($event))"
                />
                <span class="retention-item-main">
                  <span class="retention-item-title">
                    <strong>{{ candidate.display_name }}</strong>
                    <el-tag size="small" :type="candidate.safe ? 'success' : 'info'">{{ retentionStatusLabel(candidate.status) }}</el-tag>
                    <el-tag v-if="candidate.recommended_action !== 'keep'" size="small" effect="plain">{{ retentionActionLabel(candidate.recommended_action) }}</el-tag>
                  </span>
                  <code>{{ candidate.relative_path }}</code>
                  <small>{{ candidate.reason }}</small>
                </span>
                <span class="retention-item-size">
                  <strong>{{ formatBytes(candidate.size_bytes) }}</strong>
                  <small v-if="candidate.safe">预计释放 {{ formatBytes(candidate.estimated_release_bytes) }}</small>
                  <small>{{ candidate.age_days }} 天</small>
                </span>
              </label>
            </div>
            <el-empty v-else :image-size="48" description="暂无数据" />
          </section>
        </template>
        <el-empty v-else :image-size="72" description="尚未生成数据清理扫描">
          <el-button type="primary" :disabled="retentionBusy" @click="runRetentionScan()">开始扫描</el-button>
        </el-empty>
      </div>
      <template #footer>
        <el-button :disabled="retentionBusy" @click="retentionDialogVisible = false">关闭</el-button>
        <el-button type="danger" :loading="retentionBusy" :disabled="!selectedRetentionCandidates.length" data-testid="retention-execute" @click="executeRetention">执行所选项</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="editDialogVisible" class="site-edit-dialog" width="min(620px, calc(100vw - 32px))" :close-on-click-modal="false" :title="editMode === 'rename' ? '重命名局点' : '编辑局点信息'">
      <el-form label-position="top">
        <el-form-item label="局点名称" required>
          <el-input v-model="editForm.display_name" maxlength="64" show-word-limit data-testid="site-display-name-input" />
        </el-form-item>
        <template v-if="editMode === 'full'">
          <el-form-item label="线路名称">
            <el-input v-model="editForm.line_name" maxlength="128" placeholder="可选" data-testid="site-line-name-input" />
          </el-form-item>
          <el-form-item label="项目类型">
            <el-select v-model="editForm.project_type" filterable allow-create default-first-option clearable class="full-width" placeholder="选择或输入项目类型" data-testid="site-project-type-input">
              <el-option v-for="option in projectTypeOptions" :key="option" :label="option" :value="option" />
            </el-select>
          </el-form-item>
        </template>
        <el-form-item label="局点 ID"><el-input :model-value="editingSite?.site_id" readonly /></el-form-item>
        <el-form-item label="数据目录"><el-input :model-value="editingSite?.path || '不可用'" readonly /></el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="busy" @click="editDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="busy" data-testid="save-site-info" @click="saveSiteInfo">保存</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="terminalDisplayVisible" width="min(660px, 94vw)" title="局点终端配置">
      <template v-if="terminalDisplay">
        <el-alert v-if="!terminalDisplay.reference" title="当前局点没有迁移参考配置" type="info" :closable="false" />
        <table class="terminal-migration-table">
          <thead><tr><th>配置项</th><th>当前</th><th>迁移参考</th></tr></thead>
          <tbody><tr v-for="(label, field) in displayLabels" :key="field">
            <th scope="row">{{ label }}</th>
            <td>{{ terminalDisplay.current[field] }}</td>
            <td :class="{ 'terminal-migration-change': terminalDisplay.reference && terminalDisplay.reference[field] !== terminalDisplay.current[field] }">{{ terminalDisplay.reference?.[field] ?? '—' }}</td>
          </tr></tbody>
        </table>
        <p v-if="terminalDisplay.reference">字体依赖本机安装。字体缺失时请在本机重新配置。</p>
      </template>
      <template #footer>
        <el-button @click="terminalDisplayVisible = false">关闭</el-button>
        <el-button :disabled="busy || !terminalDisplay?.can_restore" @click="confirmTerminalMigration('restore')">恢复应用前配置</el-button>
        <el-button type="primary" :disabled="busy || !terminalDisplay?.reference" @click="confirmTerminalMigration('apply')">应用到当前局点</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="importDialogVisible" class="site-import-dialog" width="min(920px, 94vw)" :close-on-click-modal="false" :title="verifiedReturnMode ? '核验现场回传包' : '数据包导入预检'">
      <template v-if="verifiedReturnMode">
        <p>请从发行方的独立登记取得局点 UUID、基准 ID 和源包 ID，从采集方经独立可信渠道取得整包 SHA-256。不要用待导入包里的清单或本机重算的摘要代替。这不是数字签名认证。</p>
        <el-form label-position="top" class="return-authority-form" :disabled="busy || returnConfirming">
          <el-form-item label="目标局点（必须已登记）">
            <el-select v-model="importTargetSiteId" data-testid="return-target" :teleported="false" class="full-width" placeholder="选择接收回传的局点">
              <el-option v-for="site in sites" :key="site.site_id" :label="`${site.display_name}（${site.site_id}）`" :value="site.site_id" />
            </el-select>
          </el-form-item>
          <el-form-item label="回传文件（.ncresult）">
            <el-button data-testid="return-pick-package" :disabled="busy || returnConfirming || returnPicking" :loading="returnPicking" @click="chooseVerifiedReturnPackage">选择回传包</el-button>
            <span v-if="returnPackageName" class="return-file-name">{{ returnPackageName }}</span>
          </el-form-item>
          <el-form-item label="整包 SHA-256（64 位十六进制）">
            <el-input v-model="returnAuthorityInput.package_sha256" data-testid="return-sha" placeholder="从采集方的独立记录粘贴" autocomplete="off" :spellcheck="false" />
          </el-form-item>
          <el-form-item label="发行局点 UUID">
            <el-input v-model="returnAuthorityInput.site_uuid" data-testid="return-site-uuid" placeholder="site_uuid" autocomplete="off" :spellcheck="false" />
          </el-form-item>
          <el-form-item label="发行基准 ID（不是版本号）">
            <el-input v-model="returnAuthorityInput.baseline_id" data-testid="return-baseline" placeholder="baseline_id（小写 UUID）" autocomplete="off" :spellcheck="false" />
          </el-form-item>
          <el-form-item label="发行源包 ID（不是回传包 ID）">
            <el-input v-model="returnAuthorityInput.source_package_id" data-testid="return-source-package" placeholder="source_package_id（小写 UUID）" autocomplete="off" :spellcheck="false" />
          </el-form-item>
        </el-form>
        <el-button data-testid="return-inspect" :disabled="!returnReadyToInspect || busy || returnConfirming || returnPicking || returnInspecting" :loading="returnInspecting" @click="inspectVerifiedReturn">核验并预览</el-button>
        <p v-if="returnNotice" data-testid="return-notice" role="status">{{ returnNotice }}</p>
        <p v-else-if="verifiedReturnPreview" data-testid="return-verified" role="status">已按独立登记核验此包与目标；提交时 Backend 会再次核验。</p>
        <p v-else>填写完整并核验后才能导入。文件、目标或登记值一旦改变，必须重新核验。</p>
      </template>
      <template v-if="importInspection">
        <el-alert v-if="!verifiedReturnMode && importInspection.package_type === 'collection_return'" title="此兼容入口未核验独立发行信息；如需独立核验，请取消并选择“核验现场回传”。" type="warning" :closable="false" />
        <el-descriptions :column="2" border>
          <el-descriptions-item label="目标局点">{{ importInspection.site_name }}</el-descriptions-item>
          <el-descriptions-item label="包类型">{{ packageTypeLabel(importInspection.package_type) }}</el-descriptions-item>
          <el-descriptions-item label="局点 UUID"><code>{{ importInspection.site_uuid || '旧版包未提供' }}</code></el-descriptions-item>
          <el-descriptions-item label="版本">基准 {{ importInspection.base_revision }}<template v-if="importInspection.local_revision !== undefined"> / 本地 {{ importInspection.local_revision }}</template></el-descriptions-item>
        </el-descriptions>
        <el-alert v-if="importInspection.package_type === 'full_migration' && importInspection.contains_credentials" title="完整迁移包包含设备用户名和密码，请妥善保管。" type="warning" :closable="false" show-icon />
        <el-alert v-else-if="importInspection.package_type === 'lightweight' && importInspection.contains_credentials" title="轻量包包含设备账号、密码及连接参数，导入后可直接使用；请妥善保管数据包。" type="warning" :closable="false" show-icon />
        <el-alert v-else-if="importInspection.package_type === 'lightweight' && !importInspection.contains_credentials" title="轻量包已排除设备凭据和 WPS 连接配置。" type="info" :closable="false" show-icon />
        <el-alert v-else-if="importInspection.credential_reentry_count > 0" title="该数据包不包含设备凭据，导入后需要重新录入。" type="warning" :closable="false" show-icon />

        <p v-if="importInspection.package_type === 'lightweight'" data-testid="lightweight-merge-contract">
          轻量包按预检结果合并。未随包携带的本地记录会保留；此格式不传递删除标记，也不自动解决跨电脑冲突。
        </p>
        <div v-if="importInspection.ap_design_engineering" class="preflight-grid">
          <span><strong>{{ importInspection.ap_design_engineering.counts.devices || 0 }}</strong> 设备档案</span>
          <span><strong>{{ importInspection.ap_design_engineering.counts.rail_ap_design_version || 0 }}</strong> 设计版本</span>
          <span><strong>{{ importInspection.ap_design_engineering.counts.rail_infra_node || 0 }}</strong> 工程节点</span>
          <span><strong>{{ importInspection.ap_design_engineering.counts.rail_ap_design_point_identity || 0 }}</strong> 设计点位身份</span>
          <span><strong>{{ importInspection.ap_design_engineering.counts.rail_ap_design_association || 0 }}</strong> 设备关联记录</span>
        </div>
        <el-alert v-if="shownInspection?.engineering_conflict_reason" type="error" :title="shownInspection.engineering_conflict_reason" :closable="false" />
        <p v-if="importInspection.app_version">来源版本 {{ importInspection.app_version }}</p>
        <p v-if="importInspection.included_domains?.length">
          {{ importInspection.included_domains.map((domain) => migrationDomainNames[domain] || domain).join(' · ') }}
        </p>
        <p v-if="importInspection.trackside_snapshot">轨旁 AP 快照 · {{ importInspection.trackside_snapshot.generated_at }} · 已校验</p>
        <ul v-if="importInspection.portable_files?.length" class="portable-file-list">
          <li v-for="(file, index) in importInspection.portable_files" :key="index">
            <template v-if="file.kind === 'trackside_workbook'">轨旁 AP 工作簿 · {{ file.row_count ?? 0 }} 条</template>
            <template v-else-if="file.kind === 'terminal_display'">终端显示配置 · 保存为局点参考文件</template>
            <template v-else>{{ file.file_name || '外部图纸引用' }} · {{ ({ included: '随包迁移', missing: '源文件缺失', external: '需重新配置' })[file.status] }}</template>
          </li>
        </ul>
        <p v-if="engineeringTargetMerge && engineeringInspection?.package_type === 'lightweight' && engineeringInspection.can_import === false"
          role="status" data-testid="lightweight-merge-blocked">
          当前目标的轻量包合并已阻止。下方若有计数，仅为预检候选；本次不会新增、更新或删除任何记录。
        </p>
        <div v-if="shownInspection?.engineering_merge" class="preflight-grid">
          <span><strong>{{ shownInspection.engineering_merge.inserts }}</strong> {{ shownInspection.can_import ? '新增' : '候选新增' }}</span>
          <span><strong>{{ shownInspection.engineering_merge.updates }}</strong> {{ shownInspection.can_import ? '更新' : '候选更新' }}</span>
          <span v-if="shownInspection?.engineering_merge.new_files"><strong>{{ shownInspection.engineering_merge.new_files }}</strong> {{ shownInspection.can_import ? '新增文件' : '候选新增文件' }}</span>
          <span><strong>{{ shownInspection.engineering_merge.conflicts.length }}</strong> 冲突</span>
          <span><strong>{{ shownInspection.engineering_merge.unmatched_ap_refs.length }}</strong> 待匹配设备</span>
        </div>
        <ul v-if="shownInspection?.engineering_merge?.conflicts.length">
          <li v-for="(reason, index) in shownInspection.engineering_merge.conflicts" :key="index">{{ reason }}</li>
        </ul>
        <details v-for="publication in shownInspection?.engineering_merge?.publications" :key="publication.project_id">
          <summary>{{ publication.before_version }} → {{ publication.after_version }}（{{ publication.points.length }} 点）</summary>
          <ul><li v-for="point in publication.points" :key="point.point_id">
            {{ point.code || point.point_id }} · {{ ({ added: '新增', removed: '移除', changed: '变更' })[point.kind] || point.kind }}
            <span v-for="(values, field) in point.fields" :key="field"> · {{ field }} {{ values[0] ?? '—' }} → {{ values[1] ?? '—' }}</span>
          </li></ul>
        </details>
        <div v-if="importInspection.package_type === 'collection_return'" class="preflight-grid">
          <span><strong>{{ importInspection.new_files || 0 }}</strong> 新增文件</span>
          <span><strong>{{ importInspection.new_tasks || 0 }}</strong> 新增任务</span>
          <span><strong>{{ importInspection.updated_records || 0 }}</strong> 自动更新</span>
          <span><strong>{{ importInspection.duplicate_files || 0 }}</strong> 重复文件</span>
          <span :class="{ danger: importInspection.conflict_count > 0 }"><strong>{{ importInspection.conflict_count }}</strong> 冲突</span>
          <span :class="{ danger: importInspection.invalid_count > 0 }"><strong>{{ importInspection.invalid_count }}</strong> 无效数据</span>
          <span v-if="typeof importInspection.deletion_requests === 'number'"><strong>{{ importInspection.deletion_requests }}</strong> 项删除标记或基线缺席（不删除）</span>
          <span><strong>{{ formatBytes(importInspection.estimated_additional_bytes) }}</strong> 预计空间</span>
        </div>

        <div v-if="importInspection.package_type !== 'collection_return'" class="import-options">
          <el-radio-group v-model="importMode">
            <el-radio-button value="new">恢复为新局点</el-radio-button>
            <el-radio-button value="replace" data-testid="package-replace-mode">{{ engineeringMerge ? '合并至现有局点' : '替换现有局点' }}</el-radio-button>
          </el-radio-group>
          <el-form label-position="top">
            <template v-if="importMode === 'new'">
              <el-form-item label="局点标识"><el-input v-model="importSiteId" /></el-form-item>
              <el-form-item label="显示名称"><el-input v-model="importDisplayName" /></el-form-item>
            </template>
            <template v-else>
              <el-form-item :label="engineeringMerge ? '合并目标' : '替换目标'">
                <el-select v-model="importTargetSiteId" class="full-width" data-testid="package-merge-target" :teleported="false">
                  <el-option v-for="site in sites" :key="site.site_id" :label="site.display_name" :value="site.site_id" />
                </el-select>
              </el-form-item>
              <el-form-item v-if="!engineeringMerge" label="导入后显示名称"><el-input v-model="importDisplayName" /></el-form-item>
            </template>
          </el-form>
        </div>

        <template v-else>
          <el-alert title="导入前自动创建恢复快照；原始文件按 SHA-256 追加；删除请求不会自动执行。" type="info" :closable="false" show-icon />
          <p v-if="unresolvedIdentity" role="status" data-testid="return-identity-conflict">
            FIT-AP 序列号对应不同设备身份，不能合并设备资料。仍可仅导入原始采集数据。
          </p>
          <p v-if="structuredRecoveryPending" role="status" data-testid="return-recovery-pending">
            上一次结构化回传仍待人工核对，暂不能合并结构化数据。仍可仅导入原始采集数据。
          </p>
          <el-checkbox v-model="importRawOnly" class="raw-only-option">仅导入原始采集数据</el-checkbox>
          <p role="status" data-testid="return-lldp-preview">
            <template v-if="importRawOnly">仅导入原始采集数据，不合并 LLDP 历史。</template>
            <template v-else-if="returnLldpPreview">
              LLDP 历史预计新增 {{ returnLldpPreview.admitted }} 条，已有等价记录 {{ returnLldpPreview.already_present }} 条。
              <template v-if="(returnLldpPreview.existing_raw_unverified ?? 0) > 0">
                其中 {{ returnLldpPreview.existing_raw_unverified }} 条本次未核验原文。
              </template>
              <template v-if="returnLldpPreview.skipped > 0">
                {{ returnLldpPreview.skipped }} 条 LLDP 历史预计不合并（{{ lldpSkipReason(returnLldpPreview.reason) }}），请保留原回传包。
              </template>
            </template>
            <template v-else>预检未提供 LLDP 历史统计，不能确认是否随回传合并。</template>
          </p>

          <div v-if="importInspection.conflicts.length" class="conflict-section">
            <div class="section-heading"><strong>冲突处理</strong><span>默认保留本地值，可逐项选择回传值或手工填写。</span></div>
            <div class="conflict-table-wrap">
              <el-table :data="importInspection.conflicts" size="small" max-height="320">
                <el-table-column label="对象" min-width="150"><template #default="{ row }">{{ row.entity_type }} / {{ row.entity_id }}</template></el-table-column>
                <el-table-column prop="field" label="字段" min-width="120" />
                <el-table-column label="基准值" min-width="150"><template #default="{ row }">{{ displayValue(row.base_value) }}</template></el-table-column>
                <el-table-column label="本地值" min-width="150"><template #default="{ row }">{{ displayValue(row.local_value) }}</template></el-table-column>
                <el-table-column label="回传值" min-width="150"><template #default="{ row }">{{ displayValue(row.returned_value) }}</template></el-table-column>
                <el-table-column label="处理" width="180" fixed="right">
                  <template #default="{ row }">
                    <el-select v-if="row.resolvable !== false" v-model="conflictChoices[row.conflict_id].choice" size="small">
                      <el-option label="使用本地值" value="local" />
                      <el-option label="使用回传值" value="returned" />
                      <el-option label="手工填写" value="manual" />
                    </el-select>
                    <span v-else>设备身份待核对</span>
                  </template>
                </el-table-column>
                <el-table-column label="手工值" min-width="160" fixed="right">
                  <template #default="{ row }">
                    <el-input v-if="conflictChoices[row.conflict_id].choice === 'manual'" v-model="conflictChoices[row.conflict_id].manualValue" size="small" />
                    <span v-else>不适用</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </div>
        </template>
      </template>
      <template #footer>
        <el-button @click="importDialogVisible = false">取消</el-button>
        <el-button v-if="verifiedReturnMode" data-testid="return-submit" type="primary" :loading="busy || returnConfirming" :disabled="!verifiedReturnPreview || !importInspection?.can_import || !returnReadyToInspect || importIdentityBlocked || structuredRecoveryBlocked || busy || returnPicking || returnInspecting || returnConfirming" @click="executeImport">导入已核验回传</el-button>
        <el-button v-else data-testid="package-import-submit" type="primary" :loading="busy || engineeringChecking" :disabled="!importInspection?.can_import || importIdentityBlocked || structuredRecoveryBlocked || (engineeringTargetMerge && (!importTargetSiteId || engineeringChecking || engineeringInspection?.can_import === false))" @click="executeImport">
          {{ engineeringTargetMerge ? (engineeringPreviewReady ? '确认合并…' : '预览工程变更') : '导入并合并' }}
        </el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.product-storage-note{color:var(--nc-text-secondary);font-size:13px;margin:12px 0 0}
.return-authority-form{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));column-gap:16px}
.return-file-name{display:block;max-width:100%;overflow-wrap:anywhere;color:var(--el-text-color-secondary)}
.terminal-migration-table{width:100%;margin-top:12px;border-collapse:collapse;text-align:left;overflow-wrap:anywhere}
.terminal-migration-table :is(th,td){padding:6px;border-bottom:1px solid var(--el-border-color-lighter)}
.terminal-migration-change{font-weight:600;color:var(--el-color-primary)}
.portable-file-list{overflow-wrap:anywhere}
.site-batch-toolbar{display:flex;align-items:center;gap:14px;margin:10px 0;color:var(--el-text-color-secondary);font-size:12px}
.site-batch-toolbar .el-checkbox{flex:none}
.site-item>.el-checkbox{flex:none;align-self:flex-start;margin-top:6px}
.el-alert{margin-top:14px}
.storage-panel{padding:18px 20px;scroll-margin-top:16px;background:var(--el-bg-color);border:1px solid var(--el-border-color-light);border-radius:8px;transition:outline-color .18s ease,box-shadow .18s ease}.storage-panel--focused{outline:1px solid var(--nc-primary);box-shadow:0 0 0 3px color-mix(in srgb,var(--nc-primary),transparent 82%)}.panel-heading,.actions,.root-summary,.site-item,.site-main,.site-actions,.site-info-tags,.site-facts{display:flex;align-items:center;gap:10px}.panel-heading{justify-content:space-between;gap:18px}.panel-heading h2{margin:0 0 5px;font-size:17px}.panel-heading p{margin:0;color:var(--nc-text-secondary);font-size:13px}.actions,.site-actions{flex-wrap:wrap;justify-content:flex-end}.blocking-tasks{display:grid;gap:8px;margin-top:10px}.blocking-task{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 12px;border:1px solid var(--el-color-warning-light-5);border-radius:6px;background:var(--el-color-warning-light-9)}.blocking-task>div{display:flex;align-items:center;gap:8px;min-width:0;flex-wrap:wrap}.blocking-task code{overflow-wrap:anywhere}.blocking-task p{width:100%;margin:0;color:var(--nc-text-secondary);font-size:12px}.root-summary{margin:16px 0;padding:10px 12px;background:var(--nc-surface-muted);border-radius:6px;flex-wrap:wrap}.root-summary code{flex:1;min-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.site-list{display:grid;gap:8px}.site-item{justify-content:space-between;padding:11px 12px;border:1px solid var(--el-border-color-lighter);border-radius:6px}.site-item.active{border-color:var(--el-color-success-light-5);background:var(--el-color-success-light-9)}.site-content{display:grid;min-width:0;gap:7px}.site-main,.site-info-tags,.site-facts{min-width:0;flex-wrap:wrap}.site-main strong{font-size:14px}.site-facts code{color:var(--nc-text-secondary)}.site-facts span{color:var(--nc-text-secondary);font-size:12px}.retention-content{min-height:280px;max-height:68vh;overflow:auto;padding-right:4px}.retention-heading,.retention-heading>div,.retention-actions,.retention-meta,.retention-item-title{display:flex;align-items:center;gap:10px}.retention-heading{position:sticky;top:0;z-index:2;justify-content:space-between;padding:2px 0 12px;background:var(--el-bg-color)}.retention-heading>div:first-child{min-width:0;flex-wrap:wrap}.retention-heading code{color:var(--nc-text-secondary)}.retention-actions{flex-wrap:wrap;justify-content:flex-end}.retention-summary{display:grid;grid-template-columns:repeat(4,minmax(130px,1fr));border-block:1px solid var(--el-border-color-lighter)}.retention-summary span{min-width:0;padding:12px;border-right:1px solid var(--el-border-color-lighter)}.retention-summary span:nth-child(4n){border-right:0}.retention-summary small,.retention-summary strong{display:block}.retention-summary small{margin-bottom:4px;color:var(--nc-text-secondary)}.retention-summary strong{font-size:16px}.retention-meta{padding:10px 0;color:var(--nc-text-secondary);font-size:12px;flex-wrap:wrap}.retention-group{margin-top:14px}.retention-group-heading{display:flex;align-items:center;justify-content:space-between;padding-bottom:7px;border-bottom:1px solid var(--el-border-color)}.retention-group-heading h3{margin:0;font-size:14px}.retention-group-heading span{color:var(--nc-text-secondary);font-size:12px}.retention-list{display:grid}.retention-row{display:grid;grid-template-columns:28px minmax(0,1fr) minmax(100px,auto);align-items:center;gap:10px;padding:10px 8px;border-bottom:1px solid var(--el-border-color-lighter);cursor:pointer}.retention-row.blocked{cursor:default;background:var(--nc-surface-muted)}.retention-item-main{display:grid;min-width:0;gap:4px}.retention-item-title{min-width:0;flex-wrap:wrap}.retention-item-title strong{font-size:13px}.retention-item-main code{overflow-wrap:anywhere;color:var(--nc-text-secondary);font-size:12px}.retention-item-main small{color:var(--nc-text-secondary)}.retention-item-size{display:grid;justify-items:end;gap:3px;text-align:right}.retention-item-size small{color:var(--nc-text-secondary);font-size:11px}.site-edit-dialog :deep(.el-form){display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 14px}.site-edit-dialog :deep(.el-form-item){min-width:0}.site-edit-dialog :deep(.el-form-item:first-child),.site-edit-dialog :deep(.el-form-item:nth-child(2)),.site-edit-dialog :deep(.el-form-item:nth-child(3)){grid-column:1/-1}.preflight-grid{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr));gap:8px;margin:14px 0}.preflight-grid span{padding:9px 10px;background:var(--nc-surface-muted);border-radius:6px;color:var(--nc-text-secondary);font-size:12px}.preflight-grid strong{display:block;margin-bottom:2px;color:var(--nc-text-primary);font-size:16px}.preflight-grid .danger strong{color:var(--el-color-danger)}.import-options{display:grid;gap:14px;margin-top:16px}.import-options :deep(.el-form){display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.import-options :deep(.el-form-item){margin-bottom:0}.full-width{width:100%}.raw-only-option{margin:14px 0}.conflict-section{margin-top:4px}.section-heading{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin-bottom:8px}.section-heading span{color:var(--nc-text-secondary);font-size:12px}.conflict-table-wrap{width:100%;overflow-x:auto}.conflict-table-wrap :deep(.el-table){min-width:980px}.site-import-dialog code{overflow-wrap:anywhere}@media(max-width:900px){.panel-heading{align-items:flex-start;flex-direction:column}.actions{justify-content:flex-start}.blocking-task{align-items:flex-start;flex-direction:column}.site-item{align-items:flex-start;flex-direction:column}.site-actions{justify-content:flex-start}.retention-heading{align-items:flex-start;flex-direction:column}.retention-actions{justify-content:flex-start}.retention-summary{grid-template-columns:repeat(2,minmax(120px,1fr))}.retention-summary span:nth-child(2n){border-right:0}.retention-row{grid-template-columns:28px minmax(0,1fr)}.retention-item-size{grid-column:2;justify-items:start;text-align:left}.site-edit-dialog :deep(.el-form){grid-template-columns:1fr}.preflight-grid{grid-template-columns:repeat(2,minmax(110px,1fr))}.import-options :deep(.el-form){grid-template-columns:1fr}.section-heading{align-items:flex-start;flex-direction:column}}
</style>
