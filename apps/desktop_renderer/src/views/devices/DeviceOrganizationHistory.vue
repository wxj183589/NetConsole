<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { readDeviceStationAssignments, type DeviceStationAssignment } from '../../api/v2DeviceOrganizationHistory'
import { getRuntimeConfig } from '../../platform/runtime'
import { formatBusinessDateTime } from '../../utils/dateTime'

const props = defineProps<{ siteId: string; launchId: string; deviceId: string }>()
const expanded = ref(false)
const loading = ref(false)
const error = ref(false)
const items = ref<DeviceStationAssignment[]>([])
const next = ref<string | null>(null)
let pending: AbortController | undefined

function reset() {
  pending?.abort()
  pending = undefined
  expanded.value = loading.value = error.value = false
  items.value = []
  next.value = null
}
watch(() => [props.siteId, props.launchId, props.deviceId], reset, { flush: 'sync' })
onBeforeUnmount(reset)

function time(ns: string) {
  return formatBusinessDateTime(new Date(Number(BigInt(ns) / 1_000_000n)))
}

async function load() {
  if (loading.value || !expanded.value) return
  const request = pending = new AbortController()
  const { siteId, launchId, deviceId } = props
  function sameRuntime() {
    const runtime = getRuntimeConfig()
    return runtime.hostType === 'electron' && runtime.integerPersistentReadOnly?.siteId === siteId
      && runtime.integerPersistentReadOnly.launchId === launchId
  }
  loading.value = true
  error.value = false
  try {
    if (!sameRuntime()) throw new Error('设备档案运行范围变化')
    const page = await readDeviceStationAssignments({ siteId, launchId, deviceId }, next.value, request.signal)
    if (pending !== request) return
    if (!sameRuntime()) throw new Error('设备档案运行范围变化')
    items.value.push(...page.items)
    next.value = page.next
  } catch {
    if (pending === request) error.value = true
  } finally {
    if (pending === request) {
      pending = undefined
      loading.value = false
    }
  }
}

function toggle() {
  if (expanded.value) reset()
  else {
    expanded.value = true
    void load()
  }
}
</script>

<template>
  <el-button link type="primary" :aria-expanded="expanded" @click="toggle">
    {{ expanded ? '收起站点归属记录' : '查看站点归属记录' }}
  </el-button>
  <section v-if="expanded" aria-label="站点归属记录">
    <p v-if="error" role="alert">站点归属记录读取失败。<el-button link type="primary" @click="load">重试</el-button></p>
    <p v-else-if="loading" role="status">正在读取站点归属记录…</p>
    <p v-else-if="!items.length" role="status">暂无已核实的站点归属记录。</p>
    <ul v-if="items.length">
      <li v-for="row in items" :key="row.period_id">
        {{ row.station_name }} #{{ row.station_org_id }}
        <template v-if="row.org_id !== row.station_org_id"> · {{ row.org_name }} #{{ row.org_id }}</template>
        · {{ time(row.effective_from_ns) }} 至 {{ row.effective_until_ns === null ? '当前' : time(row.effective_until_ns) }}
      </li>
    </ul>
    <el-button v-if="next !== null && !error" link :loading="loading" @click="load">读取更多站点归属记录</el-button>
  </section>
</template>
