<script setup lang="ts" generic="Row extends object">
import { computed, ref } from 'vue'

const props = withDefaults(defineProps<{
  items?: readonly Row[]
  rowKey?: string | ((row: Row, index: number) => string)
  rowHeight?: number
  height?: number | string
  overscan?: number
  emptyText?: string
}>(), {
  items: () => [],
  rowKey: undefined,
  rowHeight: 56,
  height: 420,
  overscan: 4,
  emptyText: '暂无数据',
})

const emit = defineEmits<{ 'row-click': [row: Row, index: number] }>()
const scrollTop = ref(0)

const visible = computed(() => {
  const height = Number(props.height) || 420
  const first = Math.max(0, Math.floor(scrollTop.value / props.rowHeight) - props.overscan)
  const count = Math.ceil(height / props.rowHeight) + props.overscan * 2
  return { first, last: Math.min(props.items.length, first + count) }
})
const visibleItems = computed(() => props.items.slice(visible.value.first, visible.value.last))
const rowsHeight = computed(() => `${props.items.length * props.rowHeight}px`)
const rowsTransform = computed(() => `translateY(${visible.value.first * props.rowHeight}px)`)

function keyOf(row: Row, index: number): string {
  if (typeof props.rowKey === 'function') return props.rowKey(row, index)
  if (props.rowKey) return String((row as Record<string, unknown>)[props.rowKey] ?? index)
  return String(index)
}
</script>

<template>
  <div class="v2-virtual-list" :style="{ height: typeof height === 'number' ? `${height}px` : height }" @scroll="scrollTop = ($event.currentTarget as HTMLElement).scrollTop">
    <div v-if="!items.length" class="v2-virtual-list__empty">{{ emptyText }}</div>
    <div v-else class="v2-virtual-list__spacer" :style="{ height: rowsHeight }">
      <div class="v2-virtual-list__rows" :style="{ transform: rowsTransform }">
        <div v-for="(row, offset) in visibleItems" :key="keyOf(row, visible.first + offset)" class="v2-virtual-list__row" :style="{ height: `${rowHeight}px` }" @click="emit('row-click', row, visible.first + offset)">
          <slot :row="row" :index="visible.first + offset" />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.v2-virtual-list { position: relative; display: flex; width: 100%; min-width: 0; flex: 1 1 auto; overflow: auto; border: 1px solid var(--el-border-color-light); border-radius: 6px; background: var(--el-bg-color); }
.v2-virtual-list__spacer { position: relative; min-width: 0; }
.v2-virtual-list__rows { position: absolute; inset: 0 0 auto; min-width: 100%; will-change: transform; }
.v2-virtual-list__row { display: flex; min-width: 0; align-items: center; border-bottom: 1px solid var(--el-border-color-lighter); cursor: pointer; }
.v2-virtual-list__row:hover { background: var(--el-fill-color-light); }
.v2-virtual-list__empty { display: grid; height: 100%; place-items: center; color: var(--el-text-color-secondary); font-size: 13px; }
</style>
