<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'

import DailyRestartPanel from './DailyRestartPanel.vue'

const closeToTrayEnabled = ref(false)
const closeToTrayAvailable = ref(false)
const saving = ref(false)
const error = ref('')
let removeCloseToTrayListener: (() => void) | undefined

async function loadCloseToTray(): Promise<void> {
  const bridge = window.netconsoleDesktop
  if (!bridge?.getCloseToTrayState) return
  try {
    const state = await bridge.getCloseToTrayState()
    closeToTrayEnabled.value = state.enabled
    closeToTrayAvailable.value = state.available
  } catch {
    closeToTrayAvailable.value = false
  }
}

async function updateCloseToTray(enabled: boolean): Promise<void> {
  const bridge = window.netconsoleDesktop
  if (!bridge?.setCloseToTrayEnabled || !closeToTrayAvailable.value) return
  saving.value = true
  error.value = ''
  try {
    const state = await bridge.setCloseToTrayEnabled(enabled)
    closeToTrayEnabled.value = state.enabled
    closeToTrayAvailable.value = state.available
    ElMessage.success('窗口行为已保存。')
  } catch {
    error.value = '窗口行为保存失败。'
    await loadCloseToTray()
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  void loadCloseToTray()
  removeCloseToTrayListener = window.netconsoleDesktop?.onCloseToTrayChanged?.((state) => {
    closeToTrayEnabled.value = state.enabled
    closeToTrayAvailable.value = state.available
  })
})
onBeforeUnmount(() => removeCloseToTrayListener?.())
</script>

<template>
  <section class="v2-settings" data-testid="v2-system-settings">
    <header>
      <h1>系统设置</h1>
      <p>当前版本仅开放已接通的桌面行为设置。</p>
    </header>

    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

    <section class="settings-band">
      <h2>窗口行为</h2>
      <div class="setting-row">
        <div><strong>关闭窗口后继续驻留通知区域</strong><p>关闭窗口只隐藏界面，后台运行继续保持。</p></div>
        <el-switch v-model="closeToTrayEnabled" data-testid="v2-close-to-tray" :disabled="!closeToTrayAvailable || saving" :loading="saving" @change="updateCloseToTray" />
      </div>
      <el-alert v-if="!closeToTrayAvailable" title="当前环境不支持此设置。" type="info" :closable="false" />
      <DailyRestartPanel :settings-dirty="saving" />
    </section>

    <section class="settings-band">
      <h2>其他设置</h2>
      <p>当前 V2 产品未接通的设置项不可用。</p>
    </section>
  </section>
</template>

<style scoped>
.v2-settings { display: flex; flex-direction: column; gap: 16px; max-width: 1440px; margin: 0 auto; }
.v2-settings h1, .v2-settings h2, .v2-settings p { margin: 0; }
.v2-settings header p, .setting-row p, .settings-band > p { margin-top: 6px; color: var(--nc-text-secondary); }
.settings-band { padding: 18px 20px; background: var(--el-bg-color); border: 1px solid var(--el-border-color-light); border-radius: 8px; }
.settings-band h2 { margin-bottom: 16px; font-size: 17px; }
.setting-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
@media (max-width: 800px) { .setting-row { align-items: flex-start; flex-direction: column; } }
</style>
