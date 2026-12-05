<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { RailDesignStation } from '../../api/railApDesign'
import { designLabel as label } from './railApDesignFields'
import { applyStationPaste, prepareStationPaste } from './railApDesignWorkflow'

const props = defineProps<{ modelValue: boolean; stations: RailDesignStation[] }>()
const emit = defineEmits<{ 'update:modelValue': [open: boolean]; apply: [rows: RailDesignStation[]] }>()
const source = ref('')
const checkedSource = ref('')
const preview = computed(() => prepareStationPaste(checkedSource.value, props.stations))
const ready = computed(() => source.value === checkedSource.value && preview.value.rows.length > 0 && !preview.value.issues.length)

watch(() => props.modelValue, open => {
  if (!open) {
    source.value = ''
    checkedSource.value = ''
  }
})

function apply() {
  if (!ready.value) return
  emit('apply', applyStationPaste(props.stations, preview.value.rows, () => crypto.randomUUID()))
  emit('update:modelValue', false)
}
</script>

<template>
  <el-dialog :model-value="modelValue" :title="label('批量粘贴车站资料')" width="min(900px, 94vw)" @update:model-value="emit('update:modelValue', $event)">
    <label class="station-paste">
      <span>{{ label('按列粘贴：编号、名称、顺序、类型、共用里程、左线里程、右线里程、备注。空白列保留原值。') }}</span>
      <textarea v-model="source" rows="8" :aria-label="label('批量粘贴车站资料')"></textarea>
    </label>
    <p v-if="checkedSource && !preview.issues.length" role="status">{{ label('可应用的车站') }} {{ preview.rows.length }}</p>
    <ul v-if="preview.issues.length" role="alert">
      <li v-for="issue in preview.issues" :key="issue.line">{{ label('来源行号') }} {{ issue.line }} · {{ label(issue.reason) }}</li>
    </ul>
    <template #footer>
      <el-button :disabled="!source.trim()" @click="checkedSource = source">{{ label('预览车站资料') }}</el-button>
      <el-button type="primary" :disabled="!ready" @click="apply">{{ label('应用到草稿') }}</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.station-paste { display: grid; gap: 7px; color: var(--nc-text-secondary); }
.station-paste textarea { resize: vertical; padding: 8px; border: 1px solid var(--nc-border); border-radius: 4px; background: var(--nc-bg-page); color: var(--nc-text-primary); }
</style>
