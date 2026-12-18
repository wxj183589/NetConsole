<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiRequest } from '../../api/client'
import type { HistoryV2Event } from '../../types/historyV2'
const props = defineProps<{event: HistoryV2Event; siteId: string}>()
interface Evidence {
  site_id: string; link_id: number; session_id: string; snapshot_id: number
  train_id: string | null; car_end_label: string | null; ac_time: string | null; resolution: string
  entity_id: string | null; section: string | null; identity_source: string | null; identity_revision: number | null
}
const scope = computed(() => {
  const d = props.event.details
  if (!props.siteId || d?.archive_site !== props.siteId || !Number.isSafeInteger(d.link_id)
      || !Number.isSafeInteger(d.snapshot_id) || Number(d.link_id) < 1 || Number(d.snapshot_id) < 1
      || typeof d.session_id !== 'string' || !d.session_id) return null
  return { site: props.siteId, link: Number(d.link_id), session: d.session_id, snapshot: Number(d.snapshot_id),
    train: d.observed_train_id, clock: d.ac_time_as_stored }
})
const record = ref<Evidence | null>(null), reason = ref(''), loading = ref(false)
let controller: AbortController | null = null
watch(scope, () => { controller?.abort(); record.value = null; reason.value = ''; loading.value = false }, {flush:'sync'})
onBeforeUnmount(() => controller?.abort())
async function inspect() {
  const key = scope.value
  if (!key || loading.value) return
  controller?.abort()
  const signal = (controller = new AbortController()).signal
  loading.value = true; reason.value = ''; record.value = null
  try {
    const query = new URLSearchParams({expected_site_id: key.site, snapshot_id: String(key.snapshot), session_id: key.session})
    const data = await apiRequest<Evidence>(`/api/ac-management/mesh-links/archive/links/${key.link}/ap-evidence?${query}`, {signal, cache: 'no-store'})
    if (signal.aborted || scope.value !== key) return
    if (data.site_id !== key.site || data.link_id !== key.link || data.session_id !== key.session ||
        data.snapshot_id !== key.snapshot || (data.train_id ?? '') !== key.train || (data.ac_time ?? '') !== key.clock)
      throw new Error('归档记录已变化，请重新查询')
    record.value = data
  } catch (error) {
    if (!signal.aborted) reason.value = error instanceof Error ? error.message : '证据不可用'
  } finally { if (!signal.aborted) loading.value = false }
}
const matched = computed(() => record.value?.resolution === 'matched' && !!record.value.entity_id
  && !!record.value.identity_source && Number.isSafeInteger(record.value.identity_revision) && Number(record.value.identity_revision) > 0)
const labels: Record<string, string> = {ambiguous:'存在多个身份候选', invalid:'标识无效', unresolved:'未匹配', incomplete:'匹配证据不完整', not_recorded:'归档未记录身份映射'}
</script>
<template>
  <section aria-label="归档 AP 身份证据">
    <button v-if="scope" type="button" :disabled="loading" @click="inspect">查看该条链路的 AP 身份证据</button>
    <p v-else>无同局点归档引用，不能确认 AP 身份。</p>
    <p v-if="loading">正在读取该条归档链路…</p><p v-if="reason" role="alert">{{ reason }}</p>
    <template v-if="record">
      <p>归档列车标识：{{ record.train_id || '未记录' }} · 端别：{{ record.car_end_label || '未明确' }}</p>
      <p v-if="matched">AP 实体：{{ record.entity_id }} · 映射来源：{{ record.identity_source }} · 身份修订：{{ record.identity_revision }} · 当时的区间标签：{{ record.section || '未记录' }}</p>
      <p v-else>AP 身份未确认：{{ labels[record.resolution] || '证据不足' }}。</p>
    </template>
  </section>
</template>
