<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  clearRawCaptures, deleteRawCapture, getRawCaptureSnapshot, getSystemSettings, getTracksideOpticalSettings,
  reloadSystemSettings, saveSystemSettings, saveTracksideOpticalSettings, type TracksideOpticalSettingsSnapshot,
} from '../../api/systemSettings'
import { isFeatureEnabled } from '../../features'
import { t } from '../../i18n/runtime'
import { downloadBackendResource, getPlatformAdapter, getRuntimeConfig } from '../../platform/runtime'
import { applySystemAppearance, publishSystemAppearanceChange } from '../../settings/appearance'
import { useConfirm } from '../../components/feedback/useConfirm'
import { OPTICAL_ALARM_THRESHOLD_CHANGED } from '../../types/systemSettings'
import type { RawCaptureSnapshot, SystemSettingsSnapshot, SystemSettingsValues } from '../../types/systemSettings'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import SiteSSHRelayPanel from './SiteSSHRelayPanel.vue'
import DailyRestartPanel from './DailyRestartPanel.vue'

const emptyValues: SystemSettingsValues = {
  theme: 'light', language: 'zh_CN', theme_color: '#0078D4', iperf_path: '', fping_path: '', ipop_path: '',
  terminal_type: 'securecrt', terminal_paths: { putty: '', securecrt: '', xshell: '' },
  securecrt_sessions_root: '', ssh_port: 22, telnet_port: 23, crt_encoding: 'UTF-8', task_event_retention_days: 7,
  raw_capture_enabled: true, raw_capture_retention_days: 30, raw_capture_max_gb: 50, raw_capture_min_free_gb: 20,
  raw_capture_compression: true, raw_capture_auto_cleanup: true,
}
const { confirm } = useConfirm()
const route = useRoute()
const router = useRouter()
const v2Product = isV2ProductMode()
const snapshot = ref<SystemSettingsSnapshot | null>(null)
const baseline = ref<SystemSettingsValues | null>(null)
const form = reactive<SystemSettingsValues>(cloneValues(emptyValues))
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const rawCapture = ref<RawCaptureSnapshot | null>(null)
const rawCaptureRetentionDays = computed<number | 'unlimited'>({
  get: () => form.raw_capture_retention_days ?? 'unlimited',
  set: value => { form.raw_capture_retention_days = value === 'unlimited' ? null : value },
})
const rawCaptureMaxGb = computed<number | 'unlimited'>({
  get: () => form.raw_capture_max_gb ?? 'unlimited',
  set: value => { form.raw_capture_max_gb = value === 'unlimited' ? null : value },
})
const opticalDraft = ref('')
const nativeOptical = ref<{ scope: { siteId: string; launchId: string }; settings: TracksideOpticalSettingsSnapshot } | null>(null)
const savedOpticalThreshold = computed(() => v2Product
  ? nativeOptical.value?.settings.threshold_dbm : snapshot.value?.values.optical_rx_power_alarm_threshold)
const defaultOpticalThreshold = computed(() => v2Product
  ? nativeOptical.value?.settings.default_threshold_dbm : snapshot.value?.defaults.optical_rx_power_alarm_threshold)
const opticalThreshold = computed(() => {
  const value = opticalDraft.value.trim()
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value)) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
})
const opticalError = computed(() => opticalDirty.value && opticalThreshold.value === null
  ? t('settings.optical.invalid', '请输入有效的数值。') : '')
const opticalDirty = computed(() => savedOpticalThreshold.value !== undefined
  && (opticalThreshold.value !== savedOpticalThreshold.value
    || (opticalThreshold.value === null && opticalDraft.value.trim() !== '')))
function formatThreshold(value?: number | null): string {
  if (value == null) return ''
  const text = String(value)
  if (text.includes('e')) return text
  const [integer, fraction = ''] = text.split('.')
  return `${integer}.${fraction.padEnd(2, '0')}`
}
function resetOpticalThreshold(): void {
  opticalDraft.value = formatThreshold(defaultOpticalThreshold.value)
}
const closeToTrayEnabled = ref(true)
const closeToTrayAvailable = ref(false)
const closeToTraySaving = ref(false)
const desktopHost = Boolean(window.netconsoleDesktop)
let removeCloseToTrayListener: (() => void) | undefined
let mounted = false
const dirty = computed(() => Boolean(baseline.value && JSON.stringify(form) !== JSON.stringify(baseline.value)))
const anyDirty = computed(() => dirty.value || opticalDirty.value)
const restartSettingsDirty = ref(false)
watch(() => anyDirty.value || saving.value || restartSettingsDirty.value,
  value => window.netconsoleDesktop?.reportUnsavedSystemSettings?.(value), { flush: 'sync' })
onMounted(() => {
  mounted = true
  window.addEventListener('beforeunload', beforeUnload)
  if (v2Product) void loadNativeOptical()
  else {
    void load()
    void loadRawCapture()
  }
  void loadCloseToTrayState()
  removeCloseToTrayListener = window.netconsoleDesktop?.onCloseToTrayChanged?.((state) => {
    closeToTrayEnabled.value = state.enabled
    closeToTrayAvailable.value = state.available
  })
})
onBeforeUnmount(() => {
  mounted = false
  window.netconsoleDesktop?.reportUnsavedSystemSettings?.(false)
  window.removeEventListener('beforeunload', beforeUnload)
  if (dirty.value) restoreAppearance()
  removeCloseToTrayListener?.()
})
onBeforeRouteLeave(async () => {
  if (!anyDirty.value) return true
  try {
    if (!await confirm({ type: 'WARNING', title: '设置尚未保存', message: '放弃未保存的设置并离开？', confirmText: '放弃并离开' })) return false
    cancelChanges()
    return true
  } catch { return false }
})

async function load(): Promise<void> {
  if (v2Product) return
  loading.value = true; error.value = ''
  try {
    try { acceptSnapshot(await getSystemSettings()) }
    catch (cause) { error.value = message(cause, '系统设置加载失败') }
  } finally { loading.value = false }
}

function requireCurrentOpticalScope(scope: { siteId: string; launchId: string }): void {
  const active = getRuntimeConfig().integerPersistentReadOnly
  if (scope.siteId !== active?.siteId || scope.launchId !== active.launchId) {
    throw new Error('当前局点会话已变更，请重新加载光衰设置')
  }
}

async function loadNativeOptical(): Promise<void> {
  if (loading.value || saving.value) return
  const active = getRuntimeConfig().integerPersistentReadOnly
  if (!active) {
    error.value = '当前局点会话不可用'
    return
  }
  const scope = { siteId: active.siteId, launchId: active.launchId }
  loading.value = true
  error.value = ''
  nativeOptical.value = null
  opticalDraft.value = ''
  try {
    const settings = await getTracksideOpticalSettings(scope)
    if (!mounted) return
    requireCurrentOpticalScope(scope)
    nativeOptical.value = { scope, settings }
    opticalDraft.value = formatThreshold(settings.threshold_dbm)
  } catch (cause) {
    if (mounted) error.value = message(cause, '光衰设置加载失败')
  } finally {
    loading.value = false
  }
}

async function saveNativeOptical(): Promise<void> {
  const current = nativeOptical.value
  const threshold = opticalThreshold.value
  if (saving.value || !current || !opticalDirty.value || threshold === null) return
  saving.value = true
  error.value = ''
  try {
    requireCurrentOpticalScope(current.scope)
    const settings = await saveTracksideOpticalSettings(current.scope, threshold, current.settings.version)
    if (!mounted) return
    requireCurrentOpticalScope(current.scope)
    nativeOptical.value = { scope: current.scope, settings }
    opticalDraft.value = formatThreshold(settings.threshold_dbm)
    window.dispatchEvent(new Event(OPTICAL_ALARM_THRESHOLD_CHANGED))
    ElMessage.success('设置已保存')
  } catch (cause) {
    if (mounted) showError(cause, '光衰设置保存失败')
  } finally {
    saving.value = false
  }
}

async function loadCloseToTrayState(): Promise<void> {
  if (!window.netconsoleDesktop?.getCloseToTrayState) return
  try {
    const state = await window.netconsoleDesktop.getCloseToTrayState()
    closeToTrayEnabled.value = state.enabled
    closeToTrayAvailable.value = state.available
  } catch {
    closeToTrayAvailable.value = false
  }
}

async function loadRawCapture(): Promise<void> {
  try { rawCapture.value = await getRawCaptureSnapshot() } catch { rawCapture.value = null }
}

async function deleteRawCaptureBatch(captureId: string): Promise<void> {
  try { await deleteRawCapture(captureId); await loadRawCapture(); ElMessage.success('原始采集批次已删除') }
  catch (cause) { showError(cause, '原始采集批次删除失败') }
}

async function exportRawCaptureBatch(captureId: string): Promise<void> {
  try {
    const result = await downloadBackendResource({
      apiPath: `/api/diagnostic/raw-captures/${encodeURIComponent(captureId)}/download`,
      suggestedName: `netconsole-raw-capture-${captureId}.zip`,
    })
    if (result.status === 'saved' || result.status === 'started') ElMessage.success('原始采集批次已导出')
    else if (result.status === 'failed') ElMessage.error(result.error || '原始采集批次导出失败')
  } catch (cause) { showError(cause, '原始采集批次导出失败') }
}

async function clearRawCaptureHistory(): Promise<void> {
  if (!await confirm({ type: 'WARNING', title: '清空原始采集资料', message: '将删除当前局点所有原始采集批次，是否继续？', confirmText: '清空' })) return
  try { await clearRawCaptures(); await loadRawCapture(); ElMessage.success('原始采集资料已清空') }
  catch (cause) { showError(cause, '原始采集资料清理失败') }
}

async function updateCloseToTray(value: boolean): Promise<void> {
  if (!window.netconsoleDesktop?.setCloseToTrayEnabled || !closeToTrayAvailable.value) return
  closeToTraySaving.value = true
  try {
    const state = await window.netconsoleDesktop.setCloseToTrayEnabled(value)
    closeToTrayEnabled.value = state.enabled
    closeToTrayAvailable.value = state.available
    ElMessage.success(value ? '已启用关闭到通知区域' : '已关闭通知区域驻留')
  } catch {
    closeToTrayEnabled.value = !value
    ElMessage.error('通知区域设置保存失败')
  } finally {
    closeToTraySaving.value = false
  }
}

async function save(): Promise<void> {
  if (v2Product) return
  if (!snapshot.value || !anyDirty.value || opticalError.value) return
  saving.value = true; error.value = ''
  try {
    const values = cloneValues(form)
    if (opticalThreshold.value !== null) values.optical_rx_power_alarm_threshold = opticalThreshold.value
    const previousValues = snapshot.value.values
    const saved = await saveSystemSettings(values, snapshot.value.version)
    acceptSnapshot(saved)
    if (saved.values.theme !== previousValues.theme || saved.values.theme_color !== previousValues.theme_color
      || saved.values.language !== previousValues.language) publishSystemAppearanceChange()
    if (saved.values.optical_rx_power_alarm_threshold !== previousValues.optical_rx_power_alarm_threshold) {
      window.dispatchEvent(new Event(OPTICAL_ALARM_THRESHOLD_CHANGED))
    }
    ElMessage.success('设置已保存')
  } catch (cause) {
    restoreAppearance()
    showError(cause, '系统设置保存失败')
  } finally { saving.value = false }
}

async function reload(): Promise<void> {
  if (v2Product) return
  loading.value = true; error.value = ''
  try {
    try { acceptSnapshot(await reloadSystemSettings()); ElMessage.success('系统设置已重载') }
    catch (cause) { restoreAppearance(); showError(cause, '重载失败') }
  } finally { loading.value = false }
}

function acceptSnapshot(value: SystemSettingsSnapshot): void {
  opticalDraft.value = formatThreshold(value.values.optical_rx_power_alarm_threshold)
  snapshot.value = value; baseline.value = cloneValues(value.values); Object.assign(form, cloneValues(value.values)); previewAppearance()
}
function resetDefaults(): void { if (snapshot.value) { Object.assign(form, cloneValues(snapshot.value.defaults)); resetOpticalThreshold(); previewAppearance() } }
function cancelChanges(): void {
  if (v2Product) {
    opticalDraft.value = formatThreshold(savedOpticalThreshold.value)
    return
  }
  if (baseline.value) {
    Object.assign(form, cloneValues(baseline.value))
    opticalDraft.value = formatThreshold(baseline.value.optical_rx_power_alarm_threshold)
  }
  previewAppearance()
}
function previewAppearance(): void { applySystemAppearance(form) }
function restoreAppearance(): void { if (baseline.value) applySystemAppearance(baseline.value) }
function cloneValues(value: SystemSettingsValues): SystemSettingsValues {
  return { ...emptyValues, ...value, terminal_paths: { ...emptyValues.terminal_paths, ...value.terminal_paths } }
}
function beforeUnload(event: BeforeUnloadEvent): void { if (anyDirty.value) { event.preventDefault(); event.returnValue = '' } }

watch(() => [route.query.section, route.query.tray_site_switch], ([section]) => {
  if (section === 'external-terminal') void router.replace({ path: '/tools', query: { section } })
  else if (section === 'site-storage' || route.query.tray_site_switch) void router.replace({ name: 'site-storage', query: route.query })
}, { immediate: true })

async function selectColor(): Promise<void> {
  try {
    const result = await getPlatformAdapter().selectSettingsColor()
    if (result.color) { form.theme_color = result.color; previewAppearance() }
  } catch (cause) { showError(cause, '主题色选择失败') }
}
async function nativeAction(action: 'open_settings_config' | 'open_current_site'): Promise<void> {
  try {
    const result = await getPlatformAdapter().executeSettingsAction(action)
    if (result.success) ElMessage.success('操作已完成')
    else showError(new Error(result.error || '操作失败'), '操作失败')
  } catch (cause) { showError(cause, '本机操作失败') }
}
function showError(cause: unknown, fallback: string): void { error.value = message(cause, fallback); ElMessage.error(error.value) }
function message(cause: unknown, fallback: string): string { return cause instanceof Error && cause.message ? cause.message : fallback }
</script>

<template>
  <section class="settings-page" v-loading="loading">
    <header class="settings-toolbar">
      <div><h1>{{ t('settings.title', '系统设置') }}</h1></div>
      <div v-if="!v2Product" class="settings-actions">
        <el-tag v-if="anyDirty" type="warning">{{ t('settings.unsaved', '未保存修改') }}</el-tag>
        <el-button data-testid="cancel" :disabled="!anyDirty" @click="cancelChanges">{{ t('settings.cancel', '取消修改') }}</el-button>
        <el-dropdown trigger="click">
          <el-button data-testid="settings-more">更多设置操作</el-button>
          <template #dropdown><el-dropdown-menu>
            <el-dropdown-item data-testid="defaults" @click="resetDefaults">{{ t('settings.defaults', '恢复表单默认值') }}</el-dropdown-item>
            <el-dropdown-item data-testid="reload" @click="reload">{{ t('settings.reload', '重载') }}</el-dropdown-item>
            <el-dropdown-item data-testid="open-settings-config" @click="nativeAction('open_settings_config')">打开配置目录</el-dropdown-item>
          </el-dropdown-menu></template>
        </el-dropdown>
        <el-button data-testid="save" type="primary" :loading="saving" :disabled="!anyDirty || Boolean(opticalError)" @click="save">{{ t('settings.save', '保存') }}</el-button>
      </div>
    </header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />

    <template v-if="!v2Product">
    <section class="settings-band"><h2>{{ t('settings.appearance', '外观') }}</h2>
      <el-form class="settings-grid" label-position="top">
        <el-form-item label="主题"><el-select v-model="form.theme" data-testid="theme" @change="previewAppearance"><el-option label="浅色" value="light"/><el-option label="深色" value="dark"/><el-option label="跟随系统" value="auto"/></el-select></el-form-item>
        <el-form-item label="语言"><el-select v-model="form.language" data-testid="language" @change="previewAppearance"><el-option label="中文" value="zh_CN"/><el-option label="English" value="en_US"/></el-select></el-form-item>
        <el-form-item label="主题色"><div class="color-control"><span class="color-swatch" :style="{ background: form.theme_color }"></span><code>{{ form.theme_color }}</code><el-button data-testid="select-color" @click="selectColor">原生选择</el-button></div></el-form-item>
      </el-form>
    </section>
    </template>

    <section class="settings-band"><h2>桌面外壳</h2>
      <div class="desktop-shell-setting">
        <div>
          <strong>关闭主窗口后继续驻留通知区域</strong>
          <p>关闭窗口只暂停页面显示，Python Backend 和后台任务继续运行。</p>
        </div>
        <el-switch
          v-model="closeToTrayEnabled"
          data-testid="close-to-tray"
          :disabled="!closeToTrayAvailable || closeToTraySaving"
          :loading="closeToTraySaving"
          @change="updateCloseToTray"
        />
      </div>
      <el-alert
        v-if="desktopHost && !closeToTrayAvailable"
        title="系统托盘当前不可用，关闭主窗口将按正常退出处理。"
        type="warning"
        :closable="false"
      />
      <DailyRestartPanel
        v-if="desktopHost && isFeatureEnabled('capability.desktop_native_integration')"
        :settings-dirty="anyDirty || saving"
        @dirty="restartSettingsDirty = $event"
      />
    </section>

    <section v-if="v2Product" class="settings-band" data-testid="v2-settings-unavailable">
      <h2>其他设置</h2>
      <p class="settings-help">其余设置项暂不可用。</p>
    </section>

    <section class="settings-band">
      <div class="section-heading">
        <h2>{{ t('settings.optical.title', '光衰告警') }}</h2>
        <div v-if="v2Product" class="inline-actions">
          <el-button data-testid="reload-optical-settings" :disabled="loading || saving" @click="loadNativeOptical">重载</el-button>
          <el-button data-testid="cancel-optical-settings" :disabled="!opticalDirty || saving" @click="cancelChanges">取消修改</el-button>
          <el-button data-testid="save-optical-settings" type="primary" :loading="saving" :disabled="!opticalDirty || Boolean(opticalError) || saving" @click="saveNativeOptical">保存</el-button>
        </div>
      </div>
      <el-form class="settings-grid" label-position="top">
        <el-form-item :label="t('settings.optical.threshold', '光衰告警阈值')" :error="opticalError">
          <el-input v-model="opticalDraft" data-testid="optical-alarm-threshold"
            :aria-label="t('settings.optical.threshold', '光衰告警阈值')" :disabled="defaultOpticalThreshold === undefined || saving"
            :placeholder="savedOpticalThreshold === null ? '未配置' : undefined">
            <template #append>dBm</template>
          </el-input>
        </el-form-item>
        <div class="inline-actions">
          <el-button data-testid="reset-optical-alarm-threshold"
            :disabled="defaultOpticalThreshold === undefined || saving || opticalThreshold === defaultOpticalThreshold"
            @click="resetOpticalThreshold">{{ t('settings.optical.reset', '恢复默认') }}</el-button>
        </div>
      </el-form>
      <p class="settings-help">{{ t('settings.optical.help', '当设备光模块的接收光功率低于设定阈值时，系统将其标记为光衰告警。阈值越接近 0，告警标准越严格。') }}</p>
    </section>

    <template v-if="!v2Product">
    <section class="settings-band">
      <h2>原始采集数据</h2>
      <el-form class="settings-grid" label-position="top">
        <el-form-item label="保留原始采集数据">
          <el-switch v-model="form.raw_capture_enabled" data-testid="raw-capture-enabled" />
        </el-form-item>
        <el-form-item label="保留期限">
          <el-select v-model="rawCaptureRetentionDays" data-testid="raw-capture-retention-days">
            <el-option label="30 天（默认）" :value="30" /><el-option label="90 天" :value="90" /><el-option label="不限" value="unlimited" />
          </el-select>
        </el-form-item>
        <el-form-item label="最大容量">
          <el-select v-model="rawCaptureMaxGb" data-testid="raw-capture-max-gb">
            <el-option label="50 GB（默认）" :value="50" /><el-option label="100 GB" :value="100" /><el-option label="不限" value="unlimited" />
          </el-select>
        </el-form-item>
        <el-form-item label="磁盘最低剩余空间">
          <el-input-number v-model="form.raw_capture_min_free_gb" :min="1" data-testid="raw-capture-min-free-gb" />
        </el-form-item>
        <el-form-item label="压缩归档"><el-switch v-model="form.raw_capture_compression" /></el-form-item>
        <el-form-item label="自动清理"><el-switch v-model="form.raw_capture_auto_cleanup" /></el-form-item>
      </el-form>
      <p class="settings-help">默认关闭；仅记录后续轨旁 AP 光衰命令回显，归档留在当前局点本地，不上传云端。原始回显已做基础敏感字段脱敏，当前采集层级为解码后的命令回显。</p>
      <div v-if="rawCapture" class="raw-capture-summary">
        <span>当前局点 {{ rawCapture.usage.batches }} 个批次，{{ (rawCapture.usage.bytes / 1024 / 1024).toFixed(1) }} MB</span>
        <el-button size="small" :disabled="!rawCapture.items.length" @click="clearRawCaptureHistory">清空当前局点资料</el-button>
      </div>
      <div v-if="rawCapture?.items.length" class="raw-capture-list">
        <div v-for="item in rawCapture.items.slice(0, 10)" :key="item.capture_id" class="raw-capture-row">
          <span>{{ item.task_type }} · {{ item.status }} · {{ item.command_count }} 条命令 · {{ item.ended_at }}</span>
          <el-button size="small" @click="exportRawCaptureBatch(item.capture_id)">导出</el-button>
          <el-button size="small" @click="deleteRawCaptureBatch(item.capture_id)">删除</el-button>
        </div>
      </div>
    </section>

    <section class="settings-band">
      <h2>任务运行记录</h2>
      <el-form class="settings-grid" label-position="top">
        <el-form-item label="任务运行记录保留时间">
          <el-select v-model="form.task_event_retention_days" data-testid="task-event-retention-days">
            <el-option label="3 天" :value="3" />
            <el-option label="7 天（默认）" :value="7" />
            <el-option label="14 天" :value="14" />
            <el-option label="30 天" :value="30" />
          </el-select>
        </el-form-item>
      </el-form>
      <p class="settings-help">仅影响任务运行过程记录，不删除日志中心、任务结果、导出文件或业务数据。</p>
    </section>

    <SiteSSHRelayPanel />
    </template>


  </section>
</template>

<style scoped>
.settings-page{display:flex;flex-direction:column;gap:16px;max-width:1680px;margin:0 auto}.settings-toolbar,.settings-actions,.section-heading,.inline-actions,.color-control,.desktop-shell-setting{display:flex;align-items:center;gap:10px}.settings-toolbar,.section-heading,.desktop-shell-setting{justify-content:space-between}.settings-toolbar h1,.settings-band h2{margin:0}.settings-toolbar p,.desktop-shell-setting p,.settings-help{margin:6px 0 0;color:var(--nc-text-secondary)}.settings-actions,.inline-actions{flex-wrap:wrap;justify-content:flex-end}.settings-band{padding:18px 20px;background:var(--el-bg-color);border:1px solid var(--el-border-color-light);border-radius:8px}.settings-band h2{margin-bottom:16px;font-size:17px}.settings-grid{display:grid;grid-template-columns:repeat(3,minmax(210px,1fr));gap:0 18px}.settings-grid .wide{grid-column:span 2}.el-select,.el-input-number{width:100%}.color-swatch{width:24px;height:24px;border:1px solid var(--nc-border-strong);border-radius:4px}.site-facts{display:grid;grid-template-columns:1fr 2fr;gap:12px}.site-facts div{min-width:0}.site-facts dt{color:var(--nc-text-secondary);font-size:12px}.site-facts dd{margin:5px 0;overflow-wrap:anywhere;font-family:Consolas,monospace}.section-heading h2{margin-bottom:0}
@media(max-width:900px){.settings-toolbar,.section-heading,.desktop-shell-setting{align-items:flex-start;flex-direction:column}.settings-actions,.inline-actions{justify-content:flex-start}.settings-grid,.site-facts{grid-template-columns:1fr}.settings-grid .wide{grid-column:auto}}
.raw-capture-summary,.raw-capture-row{display:flex;align-items:center;justify-content:space-between;gap:12px}.raw-capture-list{display:flex;flex-direction:column;gap:8px;margin-top:12px}.raw-capture-row{padding:8px 0;border-top:1px solid var(--el-border-color-lighter);font-size:12px;color:var(--nc-text-secondary)}
</style>
