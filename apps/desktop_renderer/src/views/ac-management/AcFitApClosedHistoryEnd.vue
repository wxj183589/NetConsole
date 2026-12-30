<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ closedAtNs: string }>()
const beforeNs = defineModel<string>()
function localDate(millis: number) {
  const date = new Date(millis)
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()].map(part => String(part).padStart(2, '0')).join('-')
}
const closingDate = computed(() => localDate(Number(BigInt(props.closedAtNs) / 1_000_000n)))
const selectedDate = computed(() => beforeNs.value === undefined ? closingDate.value
  : localDate(Number(BigInt(beforeNs.value) / 1_000_000n) - 1))

function setEnd(event: Event) {
  const input = event.target as HTMLInputElement
  const day = input.value
  if (!day || day >= closingDate.value) {
    beforeNs.value = undefined
    input.value = closingDate.value
    return
  }
  const end = new Date(day + 'T00:00:00')
  end.setDate(end.getDate() + 1)
  if (end.getTime() > 0) beforeNs.value = String(BigInt(end.getTime()) * 1_000_000n)
}
</script>

<template>
  <label>
    截止日期（本地时间）
    <input type="date" min="1970-01-01" :max="closingDate" :value="selectedDate" @change="setEnd" />
  </label>
</template>
