<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getRuntimeConfig, getPlatformRuntimeStatus, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import GroundArchiveWmeshSwitches from './GroundArchiveWmeshSwitches.vue'
import { validWmeshWindow } from './nativeWmeshHistory'

const runtime = ref(getRuntimeConfig().integerPersistentReadOnly)
const ready = ref(getPlatformRuntimeStatus().state === 'ready')
const nativeScope = computed(() => {
  const site = activeSiteContext.value
  const binding = runtime.value
  return ready.value && binding && siteContextState.value === 'ready' && site?.siteId === binding.siteId && site.revision === binding.launchId
    ? binding : undefined
})
const end = new Date()
const range = ref<[Date, Date] | null>([new Date(end.getTime() - 3_600_000), end])
const iso = (index: 0 | 1) => {
  const value = range.value?.[index]
  return value instanceof Date && Number.isFinite(value.getTime()) ? value.toISOString() : ''
}
const valid = computed(() => validWmeshWindow(iso(0), iso(1)))
function preset(hours: number) {
  const now = new Date()
  range.value = [new Date(now.getTime() - hours * 3_600_000), now]
}
let remove: (() => void) | undefined
onMounted(() => {
  remove = onPlatformRuntimeStatusChanged(status => {
    ready.value = status.state === 'ready'
    runtime.value = getRuntimeConfig().integerPersistentReadOnly
  })
})
onBeforeUnmount(() => remove?.())
</script>

<template>
  <section class="archive-workspace">
    <header>
      <h1>车载 MR 归档回放</h1>
      <p>按接收时间读取当前局点已提交的 MR Mesh-Link 命令观测、任务原始响应及 WMESH 设备报告事件。支持核证本机和已接收的证据，不把观测推断为切换事件；原有车载 MR 专属指标分析尚未接管。此页面不启动采集。</p>
    </header>
    <div class="archive-toolbar">
      <label>接收时间范围</label>
      <el-date-picker v-model="range" type="datetimerange" range-separator="至" start-placeholder="开始时间" end-placeholder="结束时间" />
      <el-button @click="preset(1)">最近1小时</el-button>
      <el-button @click="preset(6)">最近6小时</el-button>
      <el-button @click="preset(24)">最近24小时</el-button>
    </div>
    <p v-if="!nativeScope" role="status">当前正式 V2 局点读回尚未就绪。</p>
    <p v-else-if="!valid" role="alert">请选择 24 小时以内的有效接收时间范围。</p>
    <GroundArchiveWmeshSwitches v-if="nativeScope && valid" native-mode history-only :native-scope="nativeScope" :site-id="nativeScope.siteId" mr-id="" :start-time="iso(0)" :end-time="iso(1)" />
  </section>
</template>

<style scoped>
.archive-workspace { padding: 16px; display: flex; flex-direction: column; gap: 12px }
.archive-toolbar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap }
header p { color: var(--nc-text-secondary) }
</style>
