<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { getInfrastructureApResources } from '../../../api/railInfrastructure'
import type { TracksideApBusinessPage, TracksideApBusinessRow } from '../../../types/tracksideApBusiness'

const props = defineProps<{ siteId: string }>()
const emit = defineEmits<{
  station: [row: TracksideApBusinessRow]
  switch: [row: TracksideApBusinessRow]
  archive: [row: TracksideApBusinessRow]
}>()
const page = ref(1)
const pageSize = ref(50)
const search = ref('')
const station = ref('')
const ac = ref('')
const group = ref('')
const selectedSwitch = ref('')
const assignment = ref<'' | 'identified' | 'unidentified'>('')
const result = ref<TracksideApBusinessPage>()
const loading = ref(false)
const error = ref('')
const refresh = ref(0)

const rows = computed(() => {
  const items = result.value?.items ?? []
  return selectedSwitch.value ? items.filter(item => item.switch_device_uuid === selectedSwitch.value) : items
})
const acOptions = computed(() => uniqueOptions(result.value?.items ?? [], row => row.ap_terminal_ac_id || '', row => row.ac_device_name || row.ap_terminal_ac_id || ''))
const groupOptions = computed(() => uniqueOptions(result.value?.items ?? [], row => row.ap_group_name || '', row => row.ap_group_name || ''))
const switchOptions = computed(() => uniqueOptions(result.value?.items ?? [], row => row.switch_device_uuid || '', row => row.device_name || row.switch_device_uuid || ''))

function uniqueOptions(items: TracksideApBusinessRow[], value: (row: TracksideApBusinessRow) => string, label: (row: TracksideApBusinessRow) => string) {
  const values = new Map<string, string>()
  for (const item of items) if (value(item)) values.set(value(item), label(item))
  return [...values].map(([key, text]) => ({ value: key, label: text })).sort((left, right) => left.label.localeCompare(right.label, 'zh-CN', { numeric: true }))
}

watch([() => props.siteId, page, pageSize, station, ac, group, assignment, refresh], async (_, __, cleanup) => {
  if (!props.siteId) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  loading.value = true
  error.value = ''
  try {
    const response = await getInfrastructureApResources(props.siteId, {
      station: station.value, query: search.value.trim(), ac_device_uuid: ac.value,
      ap_group: group.value, page: page.value, page_size: pageSize.value,
      recognition_status: assignment.value || undefined,
    }, controller.signal)
    if (!controller.signal.aborted) result.value = response
  } catch (issue) {
    if (!controller.signal.aborted) error.value = issue instanceof Error ? issue.message : '轨旁 AP 资源读取失败'
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

function applySearch() { page.value = 1; refresh.value++ }
watch([station, ac, group, assignment, pageSize], () => { page.value = 1 })
</script>

<template>
  <section class="ap-resource-view" aria-label="全线轨旁 AP 资源">
    <header class="resource-toolbar">
      <el-input v-model="search" clearable placeholder="AP 名称、IP、MAC、序列号" @keyup.enter="applySearch" @clear="applySearch">
        <template #append><el-button @click="applySearch">搜索</el-button></template>
      </el-input>
      <el-select v-model="station" clearable filterable placeholder="全部车站">
        <el-option v-for="item in result?.station_options || []" :key="item" :label="item" :value="item" />
      </el-select>
      <el-select v-model="selectedSwitch" clearable filterable placeholder="全部交换机">
        <el-option v-for="item in switchOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-select v-model="ac" clearable filterable placeholder="全部 AC">
        <el-option v-for="item in acOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-select v-model="group" clearable filterable placeholder="全部 AP 分组">
        <el-option v-for="item in groupOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-select v-model="assignment" clearable placeholder="全部归属状态">
        <el-option label="已确认归属" value="identified" /><el-option label="未归属 AP" value="unidentified" />
      </el-select>
      <el-button :loading="loading" @click="refresh++">刷新</el-button>
    </header>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <el-alert v-else-if="result?.partial_data || result?.unavailable_sources?.length" type="warning" title="部分数据源当前不可用，已保留可确认的 AP 资源" :closable="false" show-icon />
    <el-table v-loading="loading" :data="rows" height="100%" row-key="row_id" empty-text="没有匹配的轨旁 AP 资源">
      <el-table-column prop="ap_name" label="AP 名称" min-width="150" fixed />
      <el-table-column prop="ap_ip" label="IP" min-width="125" />
      <el-table-column prop="ap_mac" label="MAC" min-width="150" />
      <el-table-column prop="serial_number" label="序列号" min-width="140" show-overflow-tooltip />
      <el-table-column prop="model" label="型号" min-width="120" />
      <el-table-column prop="site" label="所属车站" min-width="140" />
      <el-table-column prop="device_name" label="接入交换机" min-width="150" />
      <el-table-column prop="interface_name" label="端口" min-width="120" />
      <el-table-column prop="ac_device_name" label="AC" min-width="130" />
      <el-table-column prop="ap_group_name" label="AP 分组" min-width="130" />
      <el-table-column label="归属" min-width="105">
        <template #default="{ row }"><el-tag :type="row.recognition_status === 'identified' ? 'success' : 'warning'">{{ row.recognition_status === 'identified' ? '已确认' : '未归属' }}</el-tag></template>
      </el-table-column>
      <el-table-column label="操作" min-width="210" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="emit('station', row)">定位车站</el-button>
          <el-button link type="primary" :disabled="!row.switch_device_uuid" @click="emit('switch', row)">定位交换机</el-button>
          <el-button link type="primary" :disabled="!row.ap_uuid" @click="emit('archive', row)">设备档案</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-model:current-page="page" v-model:page-size="pageSize" :page-sizes="[25,50,100,200]"
      :total="result?.total || 0" layout="total, sizes, prev, pager, next" />
  </section>
</template>

<style scoped>
.ap-resource-view { display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; gap: 8px; }
.resource-toolbar { display: grid; grid-template-columns: minmax(240px, 2fr) repeat(4, minmax(120px, 1fr)) auto; gap: 8px; }
.resource-toolbar > * { min-width: 0; }
@media (max-width: 1100px) { .resource-toolbar { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
</style>
