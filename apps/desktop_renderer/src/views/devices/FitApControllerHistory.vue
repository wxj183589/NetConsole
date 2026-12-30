<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { readFitApControllerHistory, type FitApControllerTransition } from '../../api/v2FitApControllerHistory'
import type { FitApAssignmentConnectionHistoryTarget } from '../../api/v2AcFitApConnectionHistory'
import { getRuntimeConfig } from '../../platform/runtime'
import { formatBusinessDateTime } from '../../utils/dateTime'
import AcFitApConnectionHistory from '../ac-management/AcFitApConnectionHistory.vue'
import { scopedDeviceArchiveRoute } from './deviceInventoryIdentity'

const props = defineProps<{ siteId: string; launchId: string; deviceId: string }>()
const expanded = ref(false)
const loading = ref(false)
const error = ref(false)
const items = ref<FitApControllerTransition[]>([])
const next = ref<string | null>(null)
const connection = ref<{ target: FitApAssignmentConnectionHistoryTarget; acName: string; closedAtNs?: string }>()
let pending: AbortController | undefined

function reset() {
  pending?.abort()
  pending = undefined
  expanded.value = loading.value = error.value = false
  items.value = []
  next.value = null
  connection.value = undefined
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
    const page = await readFitApControllerHistory({ siteId, launchId, deviceId }, next.value, request.signal)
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

function openConnection(row: FitApControllerTransition, previous = false) {
  const { siteId, launchId, deviceId } = props
  const acId = previous ? row.previous_ac_id : row.ac_id
  const acName = previous ? row.previous_ac_name : row.ac_name
  if (!acId || !acName) return
  connection.value = {
    target: { siteId, launchId, fitApId: deviceId, acId: String(acId),
      assignmentPeriod: previous ? String(BigInt(row.assignment_period) - 1n) : row.assignment_period },
    acName, closedAtNs: (previous ? row.effective_from_ns : row.effective_until_ns) ?? undefined,
  }
}
</script>

<template>
  <el-button link type="primary" :aria-expanded="expanded" @click="toggle">
    {{ expanded ? '收起 AC 归属历史' : '查看 AC 归属历史' }}
  </el-button>
  <section v-if="expanded" aria-label="AC 归属历史">
    <p v-if="error" role="alert">AC 归属历史读取失败。<el-button link type="primary" @click="load">重试</el-button></p>
    <p v-else-if="loading" role="status">正在读取 AC 归属历史…</p>
    <p v-else-if="!items.length" role="status">暂无已核实的 AC 归属变更。</p>
    <ul v-if="items.length">
      <li v-for="(row, index) in items" :key="row.assignment_period">
        <template v-if="row.previous_ac_id !== null">
          从 <RouterLink :to="scopedDeviceArchiveRoute(siteId, String(row.previous_ac_id))">{{ row.previous_ac_name }} #{{ row.previous_ac_id }}</RouterLink> 改派至
        </template>
        <template v-else>首次登记至</template>
        <RouterLink :to="scopedDeviceArchiveRoute(siteId, String(row.ac_id))">{{ row.ac_name }} #{{ row.ac_id }}</RouterLink>
        · {{ time(row.effective_from_ns) }}
        <template v-if="row.effective_until_ns !== null"> 至 {{ time(row.effective_until_ns) }}</template>
        <el-button link type="primary" @click="openConnection(row)">查看接入记录</el-button>
        <el-button v-if="row.previous_ac_id !== null && next === null && index === items.length - 1" link type="primary"
          @click="openConnection(row, true)">查看原 AC 接入记录</el-button>
      </li>
    </ul>
    <el-button v-if="next !== null && !error" link :loading="loading" @click="load">读取更多 AC 归属历史</el-button>
    <AcFitApConnectionHistory v-if="connection" :key="connection.target.assignmentPeriod" v-bind="connection"
      @close="connection = undefined" />
  </section>
</template>
