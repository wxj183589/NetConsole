<script setup lang="ts">
withDefaults(defineProps<{
  label?: string
  busy?: boolean
}>(), {
  label: '查询工具栏',
  busy: false,
})
defineEmits<{ submit: [] }>()
</script>

<template>
  <form class="v2-query-toolbar" :aria-label="label" :aria-busy="busy || undefined" @submit.prevent="$emit('submit')">
    <div class="v2-query-toolbar__fields"><slot /></div>
    <div v-if="$slots.actions" class="v2-query-toolbar__actions"><slot name="actions" /></div>
  </form>
</template>

<style scoped>
.v2-query-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0; padding: 5px 8px; border: 1px solid var(--el-border-color-light); border-radius: 6px; background: var(--el-bg-color); }
.v2-query-toolbar__fields { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1 1 auto; flex-wrap: wrap; }
.v2-query-toolbar__actions { display: flex; align-items: center; gap: 6px; min-width: 0; flex: 0 0 auto; flex-wrap: wrap; }
@media (max-width: 1100px) { .v2-query-toolbar { align-items: flex-start; flex-wrap: wrap; } .v2-query-toolbar__fields, .v2-query-toolbar__actions { width: 100%; } .v2-query-toolbar__actions { justify-content: flex-end; } }
</style>
