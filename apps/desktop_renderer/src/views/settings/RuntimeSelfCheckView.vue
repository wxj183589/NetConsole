<script setup lang="ts">
import { onMounted, onBeforeUnmount, onDeactivated, onActivated, ref, watch } from 'vue'
import { getRuntimeSelfCheck } from '../../api/systemSettings'
import { resolveWebSocketUrl, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode, activeSiteContext, siteContextState } from '../../stores/siteContext'
import { readV2RuntimeSelfCheck } from './v2RuntimeSelfCheck'
import type { RuntimeSelfCheckItem, RuntimeSelfCheckSnapshot } from '../../types/systemSettings'

const selfCheck = ref<RuntimeSelfCheckSnapshot | null>(null)
const selfCheckLoading = ref(false)
const selfCheckError = ref('')
const nativeSeen = ref(false)
let nativeController: AbortController | undefined
let removeStatusListener: (() => void) | undefined
let mounted = false
function invalidateNative(): void {
  nativeController?.abort()
  nativeController = undefined
  selfCheck.value = null
  selfCheckLoading.value = false
}
watch([siteContextMode,activeSiteContext,siteContextState], () => {
  if (nativeSeen.value || isV2ProductMode() || siteContextMode.value === 'v2-product') {
    nativeSeen.value = true
    invalidateNative()
  }
})
onMounted(() => {
  nativeSeen.value = isV2ProductMode() || siteContextMode.value === 'v2-product'
  if (nativeSeen.value) removeStatusListener = onPlatformRuntimeStatusChanged(() => invalidateNative())
  mounted = true
  void runSelfCheck()
})
onDeactivated(() => { if (nativeSeen.value) invalidateNative() })
onActivated(() => { if (mounted && nativeSeen.value && !selfCheckLoading.value && !selfCheck.value) void runSelfCheck() })
onBeforeUnmount(() => { removeStatusListener?.(); if (nativeSeen.value) invalidateNative() })
function message(cause: unknown, fallback: string): string { return cause instanceof Error && cause.message ? cause.message : fallback }
async function runSelfCheck(): Promise<void> {
  selfCheckError.value = ''
  if (nativeSeen.value || isV2ProductMode() || siteContextMode.value === 'v2-product') {
    nativeSeen.value = true
    invalidateNative()
    const binding = getRuntimeConfig().integerPersistentReadOnly
    if (!binding) { selfCheckError.value = '当前 V2 运行绑定不可用。'; return }
    const controller = new AbortController()
    nativeController = controller
    selfCheckLoading.value = true
    try {
      const snapshot = await readV2RuntimeSelfCheck(binding,controller.signal)
      const current = getRuntimeConfig().integerPersistentReadOnly
      if (nativeController === controller && current?.siteId === binding.siteId && current.launchId === binding.launchId) selfCheck.value = snapshot
    } catch {
      if (nativeController === controller) selfCheckError.value = '未取得当前局点的有效环境自检证据。'
    } finally {
      if (nativeController === controller) { nativeController = undefined; selfCheckLoading.value = false }
    }
    return
  }
  selfCheckLoading.value = true
  try {
    const backend = await getRuntimeSelfCheck()
    const items = [...backend.items]
    items.push({
      check_id: 'electron_bridge',
      title: 'Electron Bridge',
      status: window.netconsoleDesktop ? 'normal' : 'warning',
      message: window.netconsoleDesktop ? 'Electron 安全桥可用。' : '当前页面未检测到 Electron Bridge。',
      suggestion: window.netconsoleDesktop ? '' : '请从 NetConsole.exe 打开系统设置。',
    })
    items.push({
      check_id: 'utf8_api_round_trip',
      title: 'UTF-8 API 往返',
      status: backend.unicode_sample === '宁波地铁1号线 · 中文设备 · 任务已完成' ? 'normal' : 'error',
      message: backend.unicode_sample === '宁波地铁1号线 · 中文设备 · 任务已完成' ? 'REST API 中文往返正常。' : 'REST API 中文往返异常。',
      suggestion: backend.unicode_sample === '宁波地铁1号线 · 中文设备 · 任务已完成' ? '' : '保留日志并联系维护人员。',
    })
    items.push(await checkTaskWebSocket())
    selfCheck.value = { ...backend, items, status: aggregateSelfCheckStatus(items) }
  } catch (cause) {
    selfCheckError.value = message(cause, '环境自检失败')
  } finally {
    selfCheckLoading.value = false
  }
}

function checkTaskWebSocket(): Promise<RuntimeSelfCheckItem> {
  return new Promise((resolve) => {
    let settled = false
    let socket: WebSocket | null = null
    const finish = (item: RuntimeSelfCheckItem) => {
      if (settled) return
      settled = true
      window.clearTimeout(timer)
      socket?.close()
      resolve(item)
    }
    const timer = window.setTimeout(() => finish({
      check_id: 'websocket_unicode_round_trip', title: 'WebSocket 中文往返', status: 'error',
      message: '任务 WebSocket 中文探针超时。', suggestion: '重启 Backend 后重试。',
    }), 3000)
    try {
      socket = new WebSocket(resolveWebSocketUrl('/ws/tasks'))
      socket.onmessage = (event) => {
        try {
          const payload = JSON.parse(String(event.data)) as { type?: string; payload?: { unicode_probe?: string } }
          if (payload.type !== 'snapshot') return
          const normal = payload.payload?.unicode_probe === '宁波地铁1号线 · 任务已完成'
          finish({
            check_id: 'websocket_unicode_round_trip', title: 'WebSocket 中文往返', status: normal ? 'normal' : 'error',
            message: normal ? '任务 WebSocket 中文往返正常。' : '任务 WebSocket 中文探针不一致。',
            suggestion: normal ? '' : '重启 Backend 后重试。',
          })
        } catch {
          finish({
            check_id: 'websocket_unicode_round_trip', title: 'WebSocket 中文往返', status: 'error',
            message: '任务 WebSocket 返回无效数据。', suggestion: '重启 Backend 后重试。',
          })
        }
      }
      socket.onerror = () => finish({
        check_id: 'websocket_unicode_round_trip', title: 'WebSocket 中文往返', status: 'error',
        message: '任务 WebSocket 无法连接。', suggestion: '检查 Backend 状态后重试。',
      })
    } catch {
      finish({
        check_id: 'websocket_unicode_round_trip', title: 'WebSocket 中文往返', status: 'error',
        message: '任务 WebSocket 地址不可用。', suggestion: '请从 NetConsole.exe 打开系统设置。',
      })
    }
  })
}

function aggregateSelfCheckStatus(items: RuntimeSelfCheckItem[]): RuntimeSelfCheckSnapshot['status'] {
  if (items.some((item) => item.status === 'error')) return 'error'
  if (items.some((item) => item.status === 'warning')) return 'warning'
  return 'normal'
}

function selfCheckTagType(status: RuntimeSelfCheckItem['status']): 'success' | 'warning' | 'danger' | 'info' {
  return status === 'not_applicable' ? 'info' : status === 'normal' ? 'success' : status === 'warning' ? 'warning' : 'danger'
}

</script>

<template>
    <section class="settings-band">
      <div class="section-heading">
        <h1>正式包环境自检</h1>
        <div class="inline-actions">
          <el-tag v-if="selfCheck" :type="selfCheckTagType(selfCheck.status)">{{ selfCheck.status === 'normal' ? '正常' : selfCheck.status === 'warning' ? '警告' : '错误' }}</el-tag>
          <el-button data-testid="runtime-self-check" :loading="selfCheckLoading" @click="runSelfCheck">重新检查</el-button>
        </div>
      </div>
      <el-alert v-if="selfCheckError" :title="selfCheckError" type="error" :closable="false" />
      <div v-if="selfCheck" class="self-check-grid">
        <article v-for="item in selfCheck.items" :key="item.check_id">
          <div><strong>{{ item.title }}</strong><el-tag :type="selfCheckTagType(item.status)" size="small">{{ item.status === 'not_applicable' ? '不适用' : item.status === 'normal' ? '正常' : item.status === 'warning' ? '警告' : '错误' }}</el-tag></div>
          <p>{{ item.message }}</p><small v-if="item.suggestion">{{ item.suggestion }}</small>
        </article>
      </div>
    </section>

</template>

<style scoped>
.settings-band{max-width:1680px;margin:0 auto;padding:18px 20px;background:var(--el-bg-color);border:1px solid var(--el-border-color-light);border-radius:8px}
.section-heading,.inline-actions{display:flex;align-items:center;gap:10px}.section-heading{justify-content:space-between;margin-bottom:16px}.section-heading h1{margin:0}.inline-actions{flex-wrap:wrap}
.self-check-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.self-check-grid article{padding:12px;border:1px solid var(--el-border-color-light);border-radius:6px}.self-check-grid article>div{display:flex;align-items:center;justify-content:space-between;gap:8px}.self-check-grid p{margin:8px 0 0}.self-check-grid small{display:block;margin-top:6px;color:var(--nc-text-secondary)}
@media(max-width:900px){.self-check-grid{grid-template-columns:1fr}}
</style>
