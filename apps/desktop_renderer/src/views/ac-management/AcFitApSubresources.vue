<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import type { FitApCatalogScope } from '../../api/v2FitApCatalog'
import { listFitApSubresources, type FitApResourceKind, type FitApSubresourcePage } from '../../api/v2FitApSubresources'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
const props = defineProps<{ scope: FitApCatalogScope; fitApId: string }>()
const pages = ref<Partial<Record<FitApResourceKind, FitApSubresourcePage>>>({})
const errors = ref<Partial<Record<FitApResourceKind, string>>>({})
const busy = ref<Partial<Record<FitApResourceKind, boolean>>>({})
const requests: Partial<Record<FitApResourceKind, AbortController>> = {}
const kinds: FitApResourceKind[] = ['radios', 'wlans']
function clear() { kinds.forEach(kind => requests[kind]?.abort()); pages.value = {}; errors.value = {}; busy.value = {} }
async function load(kind: FitApResourceKind, after?: IntegerWireId) {
  requests[kind]?.abort()
  const request = requests[kind] = new AbortController()
  const scope = { ...props.scope }, ap = props.fitApId
  pages.value[kind] = undefined; errors.value[kind] = ''; busy.value[kind] = true
  try {
    const page = await listFitApSubresources(scope, ap, kind, request.signal, after)
    if (!request.signal.aborted && requests[kind] === request) pages.value[kind] = page
  } catch {
    if (!request.signal.aborted && requests[kind] === request) errors.value[kind] = '子资源暂不可读取；未知不代表没有登记资源。'
  } finally { if (requests[kind] === request) busy.value[kind] = false }
}
watch(() => [props.scope.siteId, props.scope.launchId, props.scope.acId, props.fitApId], () => {
  clear(); kinds.forEach(kind => { void load(kind) })
}, { immediate: true })
onBeforeUnmount(clear)
</script>
<template>
  <section data-testid="fit-ap-subresources">
    <p>已登记的 Static 子资源身份，不代表在线、启用状态或实时 WLAN 观测。</p>
    <div v-for="kind in kinds" :key="kind" :data-resource-kind="kind">
      <h4>{{ kind === 'radios' ? 'Radio ID' : 'WLAN ID' }}</h4>
      <p v-if="busy[kind]">正在读取…</p>
      <p v-if="errors[kind]" role="alert">{{ errors[kind] }}</p>
      <p v-if="pages[kind]">{{ pages[kind]!.items.length ? pages[kind]!.items.join('、') : '本页无已登记子资源' }}</p>
      <el-button :disabled="busy[kind]" @click="load(kind)">回到首页</el-button>
      <el-button :disabled="busy[kind] || pages[kind]?.next_after_id == null" @click="load(kind, pages[kind]!.next_after_id!)">下一页</el-button>
    </div>
  </section>
</template>
