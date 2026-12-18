<script setup lang="ts">
import { computed } from 'vue'
import type { GroundArchiveOutcome } from '../../types/groundUnattended'

const props = defineProps<{ outcome: GroundArchiveOutcome; runId: string }>()
const descriptions: Record<GroundArchiveOutcome['kind'], { title: string; detail: string }> = {
  READY: { title: '归档目录已登记', detail: '可按运行编号在历史归档单独校验这个 ZIP。' },
  OWNERSHIP_CONFLICT: { title: '归档被原文归属保护阻止', detail: '同日目录还有其他运行的已登记原文。本次未发布归档 ZIP，系统未自动清理这些原文。' },
  ZIP_FAILED: { title: '归档 ZIP 生成或校验失败', detail: '没有完成本次归档；应分别核对本次原始记录与归档目录。' },
  PROJECTION_DEFERRED: { title: '原文已保存，结构化解析待恢复', detail: '待解析不等于原文丢失，本次未完成归档。' },
  RAW_INCOMPLETE: { title: '原始记录有缺口或尚未确认', detail: '不能作为完整归档发布。' },
}
const notice = computed(() => descriptions[props.outcome.kind])
const conflicting = computed(() => (props.outcome.conflicting_run_ids || []).filter(id => id !== props.runId && /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/.test(id)).slice(0, 8))
</script>

<template>
  <section v-if="notice" class="archive-outcome" data-testid="ground-archive-outcome" role="status">
    <strong>{{ notice.title }}</strong>
    <p>{{ notice.detail }}</p>
    <small>本次运行 <code>{{ runId }}</code></small>
    <small v-if="outcome.kind === 'OWNERSHIP_CONFLICT' && conflicting.length">
      相关运行 <code v-for="id in conflicting" :key="id">{{ id }}</code><template v-if="outcome.more_conflicting_runs"> 等</template>
    </small>
  </section>
</template>

<style scoped>
.archive-outcome { margin-block: 0.55rem; }
.archive-outcome p { margin-block: 0.2rem; }
.archive-outcome small { display: block; overflow-wrap: anywhere; }
.archive-outcome code + code { margin-inline-start: 0.6rem; }
</style>
