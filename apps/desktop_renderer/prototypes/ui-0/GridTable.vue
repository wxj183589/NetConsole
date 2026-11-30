<script setup lang="ts">
defineProps<{ columns: string[]; rows: { id: string; cells: (string | number)[] }[]; selected?: string }>()
defineEmits<{ select: [id: string] }>()
</script>

<template>
  <div class="table-scroll">
    <table>
      <thead><tr><th v-for="column in columns" :key="column" scope="col">{{ column }}</th></tr></thead>
      <tbody>
        <tr v-for="row in rows" :key="row.id" :class="{ chosen: row.id === selected }" @click="$emit('select', row.id)">
          <td v-for="(cell, index) in row.cells" :key="index">
            <slot :name="'col-' + index" :cell="cell" :row="row">
              <button v-if="index === 0" class="text-button mono" :aria-pressed="row.id === selected" @click.stop="$emit('select', row.id)">{{ cell }}</button>
              <template v-else>{{ cell }}</template>
            </slot>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-if="!rows.length" class="empty">没有匹配记录</p>
  </div>
</template>
