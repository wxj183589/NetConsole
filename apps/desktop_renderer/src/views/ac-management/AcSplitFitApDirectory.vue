<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { listIntegerCatalogDevices, integerQuickPingIdText, type IntegerCatalogDevice, type IntegerWireId } from '../../api/v2IntegerCatalog'
import AcFitApCatalog from './AcFitApCatalog.vue'
const props = defineProps<{ scope: { siteId: string; launchId: string } }>()
const rows = ref<IntegerCatalogDevice[]>([])
const selected = ref<string>()
const next = ref<IntegerWireId | null>(null)
const loading = ref(false), error = ref('')
let request: AbortController | undefined
const id = (value: IntegerWireId) => integerQuickPingIdText(value)
const verifiedId = (value: IntegerWireId): string => {
  const result = id(value)
  if (!result) throw new Error('invalid integer identity')
  return result
}
async function load(after?: IntegerWireId) {
  request?.abort()
  const current = request = new AbortController(), scope = { ...props.scope }
  rows.value = []; selected.value = undefined; next.value = null; error.value = ''; loading.value = true
  try {
    const page = await listIntegerCatalogDevices(scope.siteId, { kind: 'ac', limit: 100, afterId: after, signal: current.signal })
    if (current.signal.aborted || request !== current || props.scope.siteId !== scope.siteId || props.scope.launchId !== scope.launchId) return
    if (id(page.site_id) !== scope.siteId || page.launch_id !== scope.launchId || !Array.isArray(page.items)
      || page.items.length > 100 || typeof page.has_more !== 'boolean') throw new Error('AC scope changed')
    let prior = after === undefined ? 0n : BigInt(after)
    for (const row of page.items) {
      const identity = id(row.device_id)
      if (!identity || row.kind !== 'ac' || typeof row.name !== 'string' || !row.name.trim() || typeof row.retired !== 'boolean'
        || BigInt(identity) <= prior) throw new Error('invalid AC directory')
      prior = BigInt(identity)
    }
    if (page.has_more ? !page.items.length || id(page.next_cursor!) !== id(page.items.at(-1)!.device_id) : page.next_cursor !== null) throw new Error('invalid AC cursor')
    rows.value = page.items; next.value = page.has_more ? page.next_cursor : null
  } catch {
    if (!current.signal.aborted && request === current) error.value = 'AC 目录暂不可读取；未知不代表没有 AC 或 FIT-AP。'
  } finally { if (request === current) loading.value = false }
}
watch(() => props.scope.siteId + ':' + props.scope.launchId, () => { void load() }, { immediate: true })
onBeforeUnmount(() => request?.abort())
</script>
<template>
  <section data-testid="split-wireless-directory">
    <h2>无线管理 · 独立 FIT-AP 只读目录</h2>
    <p>仅查看已登记的 AC 及所属独立 FIT-AP；不提供采集、写入或旧设备详情。</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <button :disabled="loading" @click="load()">刷新 AC</button>
    <ul><li v-for="row in rows" :key="verifiedId(row.device_id)"><button @click="selected = verifiedId(row.device_id)">{{ row.name }} #{{ row.device_id }}</button></li></ul>
    <p v-if="!loading && !error && !rows.length">本页暂无已登记 AC。</p>
    <button v-if="next !== null" :disabled="loading" @click="load(next!)">下一页 AC</button>
    <AcFitApCatalog v-if="selected" :key="scope.siteId + ':' + scope.launchId + ':' + selected" :scope="{ ...scope, acId: selected }" />
  </section>
</template>
