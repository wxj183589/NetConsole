<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId } from 'vue'
import { getFitApPointMetadata, patchFitApPointMetadata } from '../../api/v2FitApPointMetadata'
import type { FitApPointMetadata, FitApPointPatch, FitApPointTarget } from '../../api/v2FitApPointMetadata'
import { ApiRequestError } from '../../api/client'

const { target } = defineProps<{ target: FitApPointTarget }>()
const id = useId()
const point = ref<FitApPointMetadata>()
const mileage = ref('')
const locationNote = ref('')
const busy = ref(false)
const status = ref('')
const error = ref('')
let request: AbortController | undefined

const patch = computed<FitApPointPatch>(() => {
  if (!point.value) return {}
  const fields: FitApPointPatch = {}
  const nextMileage = mileage.value.trim() || null
  const nextNote = locationNote.value.trim() || null
  if (nextMileage !== point.value.mileage) fields.mileage = nextMileage
  if (nextNote !== point.value.location_note) fields.location_note = nextNote
  return fields
})
const dirty = computed(() => Object.keys(patch.value).length > 0)

function show(value: FitApPointMetadata) {
  point.value = value
  mileage.value = value.mileage ?? ''
  locationNote.value = value.location_note ?? ''
}

async function load() {
  if (busy.value) return
  const current = request = new AbortController()
  busy.value = true
  status.value = ''
  error.value = ''
  try {
    const result = await getFitApPointMetadata(target, current.signal)
    if (!current.signal.aborted) show(result)
  } catch {
    if (!current.signal.aborted) error.value = '点位资料读取失败，请重试。'
  } finally {
    if (!current.signal.aborted) busy.value = false
  }
}

async function save() {
  const before = point.value
  if (busy.value || !before?.editable || !dirty.value) return
  const current = request = new AbortController()
  busy.value = true
  status.value = ''
  error.value = ''
  try {
    const result = await patchFitApPointMetadata(target, before, patch.value, current.signal)
    if (!current.signal.aborted) {
      show(result)
      status.value = '点位资料已保存'
    }
  } catch (cause) {
    if (!current.signal.aborted) {
      error.value = cause instanceof ApiRequestError && cause.status === 422
        ? '里程或点位说明格式无效。里程可输入米数或 K12+345 格式。'
        : '点位资料保存未确认，请核对后重试。'
    }
  } finally {
    if (!current.signal.aborted) busy.value = false
  }
}

onBeforeUnmount(() => request?.abort())
</script>

<template>
  <section class="point-metadata" aria-label="点位资料">
    <el-button v-if="!point" :loading="busy" @click="load">点位资料</el-button>
    <form v-else class="point-metadata-form" @submit.prevent="save">
      <label :for="id + '-mileage'">里程</label>
      <el-input :id="id + '-mileage'" v-model="mileage" :disabled="busy" :readonly="!point.editable" maxlength="64" />
      <label :for="id + '-note'">点位说明</label>
      <el-input :id="id + '-note'" v-model="locationNote" type="textarea" :disabled="busy" :readonly="!point.editable" maxlength="2000" />
      <div v-if="point.editable" class="point-metadata-actions">
        <el-button type="primary" native-type="submit" :loading="busy" :disabled="!dirty">保存点位资料</el-button>
        <el-button v-if="error" :disabled="busy" @click="load">重新读取</el-button>
      </div>
    </form>
    <p v-if="status" role="status">{{ status }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.point-metadata { margin-block: 0.75rem; }
.point-metadata-form { display: grid; grid-template-columns: max-content minmax(0, 1fr); align-items: start; gap: 0.5rem 0.75rem; }
.point-metadata-form label { line-height: 2rem; }
.point-metadata-actions { grid-column: 2; display: flex; flex-wrap: wrap; gap: 0.5rem; }
</style>
