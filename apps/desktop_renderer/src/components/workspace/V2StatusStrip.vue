<script setup lang="ts">
export interface V2StatusStripItem {
  label: string
  value: string | number
  tone?: 'default' | 'success' | 'warning' | 'danger'
  title?: string
}

withDefaults(defineProps<{
  items: readonly V2StatusStripItem[]
  ariaLabel?: string
}>(), {
  ariaLabel: '数据状态',
})
</script>

<template>
  <section class="v2-status-strip" :aria-label="ariaLabel">
    <span v-for="item in items" :key="item.label" class="v2-status-strip__item" :class="`is-${item.tone || 'default'}`" :title="item.title">
      <span>{{ item.label }}</span>
      <b>{{ item.value }}</b>
    </span>
  </section>
</template>

<style scoped>
.v2-status-strip { display: flex; align-items: center; gap: 0; min-width: 0; min-height: 28px; padding: 4px 8px; overflow-x: auto; background: var(--el-fill-color-light); color: var(--el-text-color-secondary); font-size: 12px; white-space: nowrap; }
.v2-status-strip__item { display: inline-flex; align-items: baseline; gap: 5px; min-width: max-content; }
.v2-status-strip__item + .v2-status-strip__item::before { margin: 0 10px; color: var(--el-border-color); content: '·'; }
.v2-status-strip b { color: var(--el-text-color-primary); font-weight: 600; }
.v2-status-strip .is-success b { color: var(--el-color-success); }
.v2-status-strip .is-warning b { color: var(--el-color-warning); }
.v2-status-strip .is-danger b { color: var(--el-color-danger); }
</style>
