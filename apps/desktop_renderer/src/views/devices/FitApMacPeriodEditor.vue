<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { requestFitApMacPeriod, type FitApMacPeriod, type InventoryDetail } from '../../api/v2DeviceInventory'
import { useConfirm } from '../../components/feedback/useConfirm'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { identity } from './deviceInventoryIdentity'

const props = defineProps<{ siteId: string; launchId: string; detail: InventoryDetail; disabled?: boolean }>()
const { confirm } = useConfirm()
const open = ref(false)
const busy = ref(false)
const notice = ref('')
const current = ref<FitApMacPeriod | null>(null)
const mac = ref('')
const vendor = ref('')
const evidence = ref('')
let revision = 0

const target = computed(() => {
  const { siteId, launchId, detail } = props
  const runtime = getRuntimeConfig()
  if (siteContextState.value !== 'ready' || activeSiteContext.value?.siteId !== siteId
      || activeSiteContext.value.revision !== launchId || runtime.hostType !== 'electron'
      || runtime.integerPersistentReadOnly?.siteId !== siteId || runtime.integerPersistentReadOnly.launchId !== launchId
      || identity(detail.site_id) !== siteId || detail.launch_id !== launchId || detail.device.kind !== 'fit_ap'
      || detail.device.retired || detail.controller_id === null || detail.controller_assignment_period == null) return null
  const period = detail.controller_assignment_period
  return { siteId, launchId, fitApId: identity(detail.device.device_id), acId: identity(detail.controller_id),
    assignmentPeriod: period === '0' ? period : identity(period) }
})

function reset() {
  revision++
  open.value = false
  busy.value = false
  current.value = null
  mac.value = ''
  vendor.value = ''
  evidence.value = ''
  notice.value = ''
}
watch(target, reset, { flush: 'sync' })
onBeforeUnmount(reset)

type ScopedTarget = NonNullable<typeof target.value>
function verify(scope: ScopedTarget, receipt: Awaited<ReturnType<typeof requestFitApMacPeriod>>) {
  if (identity(receipt.site_id) !== scope.siteId || receipt.launch_id !== scope.launchId
      || identity(receipt.fit_ap_id) !== scope.fitApId || identity(receipt.ac_id) !== scope.acId
      || receipt.assignment_period !== scope.assignmentPeriod) throw new Error('FIT-AP scope changed')
  return receipt.period
}

async function load() {
  const scope = target.value
  if (!scope || props.disabled || busy.value) return
  const expected = revision
  busy.value = true
  notice.value = ''
  try {
    const row = verify(scope, await requestFitApMacPeriod(scope))
    if (revision !== expected) return
    current.value = row
    open.value = true
  } catch {
    if (revision === expected) notice.value = '无法读取物理 MAC，请刷新设备详情后重试。'
  } finally {
    if (revision === expected) busy.value = false
  }
}

async function save() {
  const scope = target.value
  const selected = current.value
  const reference = evidence.value.trim()
  if (!scope || props.disabled || busy.value || !reference || (!selected && (!mac.value.trim() || !vendor.value.trim()))) return
  const change = selected
    ? { period_id: identity(selected.period_id), evidence_reference: reference }
    : { mac: mac.value.trim(), vendor: vendor.value.trim(), evidence_reference: reference }
  const title = selected ? '结束物理 MAC 有效期' : '登记 FIT-AP 物理 MAC'
  const message = selected
    ? '确认结束 ' + selected.mac + ' 自本次核验时刻起的有效期？原有效期和历史关联会保留。'
    : '请确认 ' + change.mac + ' 是本机实物标签或已核实台账中的物理 MAC。有效期从本次登记起算。'
  const expected = revision
  busy.value = true
  notice.value = ''
  try {
    if (!await confirm({ type: 'WARNING', title, message, confirmText: '确认' }) || revision !== expected || props.disabled) return
    const row = verify(scope, await requestFitApMacPeriod(scope, change))
    if (revision !== expected) return
    if (!row || (selected
      ? identity(row.period_id) !== identity(selected.period_id) || row.effective_until_ns === null || row.close_evidence_reference !== reference
      : row.effective_until_ns !== null || row.evidence_reference !== reference || row.vendor !== vendor.value.trim())) {
      throw new Error('FIT-AP MAC receipt changed')
    }
    current.value = selected ? null : row
    mac.value = ''
    vendor.value = ''
    evidence.value = ''
    notice.value = selected ? '已结束当前有效期。' : '已登记物理 MAC。'
  } catch {
    if (revision === expected) {
      reset()
      notice.value = '操作未确认，请重新读取物理 MAC 后核对。'
    }
  } finally {
    if (revision === expected) busy.value = false
  }
}
</script>

<template>
  <div>
    <el-button v-if="!open" link :disabled="disabled || !target" :loading="busy" @click="load">管理物理 MAC</el-button>
    <form v-else @submit.prevent="save">
      <p v-if="current">{{ current.mac }} · {{ current.vendor }} · {{ current.evidence_reference }}</p>
      <template v-else>
        <label>物理 MAC <input v-model="mac" maxlength="32" required :disabled="busy || disabled" /></label>
        <label>设备厂商 <input v-model="vendor" maxlength="64" required :disabled="busy || disabled" /></label>
      </template>
      <label>核验证据编号 <input v-model="evidence" maxlength="255" required :disabled="busy || disabled" /></label>
      <el-button native-type="submit" type="primary" :disabled="disabled || !target" :loading="busy">
        {{ current ? '结束有效期' : '登记' }}
      </el-button>
      <el-button native-type="button" :disabled="busy" @click="reset">关闭</el-button>
    </form>
    <p v-if="notice" role="status">{{ notice }}</p>
  </div>
</template>
