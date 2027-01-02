<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId } from 'vue'
import { getFitApPointMetadata, patchFitApPointMetadata } from '../../api/v2FitApPointMetadata'
import type { FitApPointDirection, FitApPointMetadata, FitApPointPatch, FitApPointTarget } from '../../api/v2FitApPointMetadata'
import { ApiRequestError } from '../../api/client'
import { readHistoryLocations } from '../../api/v2HistoryLocationScope'
import { integerQuickPingIdText } from '../../api/v2IntegerCatalog'

const { target } = defineProps<{ target: FitApPointTarget }>()
const id = useId()
const point = ref<FitApPointMetadata>()
const mileage = ref('')
const direction = ref<FitApPointDirection | ''>('')
const directionLabels = { UP: '上行', DOWN: '下行' }
const locationNote = ref('')
const stationId = ref('')
const stationOptions = ref<{ id: string; label: string }[]>()
const stationLoading = ref(false)
const stationError = ref('')
const busy = ref(false)
const status = ref('')
const error = ref('')
let request: AbortController | undefined
let stationRequest: AbortController | undefined

const patch = computed<FitApPointPatch>(() => {
  if (!point.value) return {}
  const fields: FitApPointPatch = {}
  const nextMileage = mileage.value.trim() || null
  const nextNote = locationNote.value.trim() || null
  if (nextMileage !== point.value.mileage) fields.mileage = nextMileage
  if (nextNote !== point.value.location_note) fields.location_note = nextNote
  if ((direction.value || null) !== point.value.direction) fields.direction = direction.value || null
  const currentStation = point.value.station_override ? integerQuickPingIdText(point.value.station_override.org_id) : null
  if ((stationId.value || null) !== currentStation) fields.station_org_id = stationId.value || null
  return fields
})
const dirty = computed(() => Object.keys(patch.value).length > 0)
const stationChoices = computed(() => {
  const saved = point.value?.station_override
  const options = stationOptions.value ?? []
  if (!saved) return options
  const savedId = integerQuickPingIdText(saved.org_id)
  if (!savedId || options.some(option => option.id === savedId)) return options
  return [{ id: savedId, label: saved.name + '（' + savedId + '）' }, ...options]
})

function show(value: FitApPointMetadata) {
  point.value = value
  mileage.value = value.mileage ?? ''
  locationNote.value = value.location_note ?? ''
  direction.value = value.direction ?? ''
  stationId.value = value.station_override ? integerQuickPingIdText(value.station_override.org_id) || '' : ''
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

async function loadStations(visible: boolean) {
  if (!visible || stationLoading.value) return
  const current = stationRequest = new AbortController()
  stationLoading.value = true
  stationError.value = ''
  try {
    const locations = await readHistoryLocations(target, current.signal)
    if (!current.signal.aborted) {
      stationOptions.value = locations.filter(location => location.kind === 'STATION').map(location => ({
        id: location.id, label: location.label + '（' + location.id + '）',
      }))
    }
  } catch {
    if (!current.signal.aborted) stationError.value = '车站目录读取失败，请重新打开选择框。'
  } finally {
    if (!current.signal.aborted) stationLoading.value = false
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

onBeforeUnmount(() => {
  request?.abort()
  stationRequest?.abort()
})
</script>

<template>
  <section class="point-metadata" aria-label="点位资料">
    <el-button v-if="!point" :loading="busy" @click="load">点位资料</el-button>
    <form v-else class="point-metadata-form" @submit.prevent="save">
      <label :for="id + '-mileage'">里程</label>
      <el-input :id="id + '-mileage'" v-model="mileage" :disabled="busy" :readonly="!point.editable" maxlength="64" />
      <label :for="id + '-note'">点位说明</label>
      <el-input :id="id + '-note'" v-model="locationNote" type="textarea" :disabled="busy" :readonly="!point.editable" maxlength="2000" />
      <label v-if="point.editable" :for="id + '-direction'">线路方向</label>
      <span v-else>线路方向</span>
      <el-select v-if="point.editable" :id="id + '-direction'" v-model="direction" :disabled="busy">
        <el-option label="未设置" value="" />
        <el-option v-for="(label, value) in directionLabels" :key="value" :label="label" :value="value" />
      </el-select>
      <span v-else>{{ point.direction ? directionLabels[point.direction] : '—' }}</span>
      <label v-if="point.editable" :for="id + '-station'">车站覆盖</label>
      <span v-else>车站覆盖</span>
      <div>
        <el-select v-if="point.editable" :id="id + '-station'" v-model="stationId" filterable
          :disabled="busy" :loading="stationLoading" placeholder="选择已登记车站" @visible-change="loadStations">
          <el-option v-for="item in stationChoices" :key="item.id" :label="item.label" :value="item.id" />
        </el-select>
        <span v-else>{{ point.station_override?.name || '—' }}</span>
        <el-button v-if="point.editable && stationId" text :disabled="busy" @click="stationId = ''">清除覆盖</el-button>
        <p v-if="stationError" role="alert">{{ stationError }}</p>
      </div>
      <span>有效车站</span>
      <span>{{ point.effective_station?.name || '—' }}</span>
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
