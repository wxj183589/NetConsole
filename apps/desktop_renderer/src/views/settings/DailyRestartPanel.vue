<script setup lang="ts">
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import type { DailyRestartState } from '../../../../desktop_electron/src/shared/bridge'
import { t } from '../../i18n/runtime'
import { useConfirm } from '../../components/feedback/useConfirm'

defineProps<{ settingsDirty: boolean }>()
const emit = defineEmits<{ dirty: [boolean] }>()
const desktop = window.netconsoleDesktop
const { confirm } = useConfirm()
const state = ref<DailyRestartState>()
const time = ref('')
const enabled = ref(false)
const busy = ref(false)
const error = ref('')
const restartOutcomeLabel = {
  recovered: t('restart.result.recovered', '已恢复'),
  failed: t('restart.result.failed', '未完成'),
  skipped: t('restart.result.skipped', '已跳过'),
}
const changed = computed(() => Boolean(state.value && (
  time.value !== state.value.time || enabled.value !== state.value.enabled
)))
watch(changed, value => emit('dirty', value), { flush: 'sync' })
let timer: ReturnType<typeof setInterval> | undefined
let requestVersion = 0

async function refresh() {
  if (busy.value || !desktop?.getDailyRestartState) return
  const version = ++requestVersion
  try {
    const next = await desktop.getDailyRestartState()
    if (version !== requestVersion) return
    if (!changed.value) {
      time.value = next.time
      enabled.value = next.enabled
    }
    state.value = next
  } catch {
    if (!state.value && version === requestVersion) error.value = t('restart.load_failed', '无法读取重启设置')
  }
}

function activate() {
  if (timer) return
  void refresh()
  timer = setInterval(() => { void refresh() }, 15_000)
}

function deactivate() {
  clearInterval(timer)
  timer = undefined
  requestVersion++
}

onMounted(activate)
onActivated(activate)
onDeactivated(deactivate)
onUnmounted(() => { deactivate(); emit('dirty', false) })

async function save() {
  if (busy.value || !desktop?.setDailyRestartSettings) return
  requestVersion++
  busy.value = true
  error.value = ''
  try {
    state.value = await desktop.setDailyRestartSettings({ time: time.value, enabled: enabled.value })
  } catch {
    error.value = t('restart.save_failed', '重启设置保存失败')
  } finally {
    busy.value = false
  }
}

async function restart() {
  if (!desktop || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const accepted = await confirm({
      type: 'WARNING',
      title: t('restart.now', '立即重启'),
      message: t('restart.confirm', '关闭并重新启动 NetConsole？'),
      confirmText: t('restart.now', '立即重启'),
    })
    if (!accepted) return
    const result = await desktop.restartApplication()
    if (!result.success) error.value = result.error || t('restart.failed', 'NetConsole 重启失败')
  } catch {
    error.value = t('restart.failed', 'NetConsole 重启失败')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="restart-settings">
    <el-checkbox v-model="enabled" :disabled="busy || !state">{{ t('restart.automatic', '自动重启') }}</el-checkbox>
    <label>{{ t('restart.time', '重启时间') }}
      <input v-model="time" type="time" :disabled="busy || !state || !enabled">
    </label>
    <el-button :disabled="busy || !changed || !time" @click="save">{{ t('settings.save', '保存') }}</el-button>
    <el-button :disabled="busy || settingsDirty || changed || state?.restarting" @click="restart">{{ t('restart.now', '立即重启') }}</el-button>
    <div v-if="state?.restarting" role="status">{{ t('restart.restarting', '正在安全重启') }}</div>
    <div v-else-if="state?.pending" role="status">{{ t('restart.pending', '等待空闲后重启') }}</div>
    <div v-if="state?.nextRestartAt">
      {{ t('restart.next', '下次重启') }} {{ new Date(state.nextRestartAt).toLocaleString() }}
    </div>
    <div v-if="state?.lastResult">
      {{ t('restart.last', '上次重启') }} {{ new Date(state.lastResult.at).toLocaleString() }}
      · {{ restartOutcomeLabel[state.lastResult.outcome] }}
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
  </div>
</template>

<style scoped>
.restart-settings { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 14px; }
input { margin-inline-start: 5px; color: inherit; background: var(--el-bg-color); border: 1px solid var(--el-border-color); border-radius: 4px; padding: 4px; }
</style>
