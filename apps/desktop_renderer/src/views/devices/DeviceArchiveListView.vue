<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Search } from '@element-plus/icons-vue'
import { listDevices } from '../../api/deviceManagement'
import { apiErrorDetail } from '../../api/client'
import { t } from '../../i18n/runtime'
import { usePageLoad } from '../../composables/usePageLoad'
import type { DevicePage } from '../../types/deviceManagement'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const searchInput = ref('')
const { data: result, state, error, showSkeleton, load: requestPage, clear } = usePageLoad<DevicePage>(page => !page.items.length)
const loadErrorTitle = computed(() => {
  const detail = apiErrorDetail(error.value)
  if (detail.status === 401 || detail.status === 403) return t('device_archive.load_denied', '当前账号无权读取设备档案')
  if (['REQUEST_TIMEOUT', 'RAW_QUERY_TIMEOUT'].includes(detail.code)) return t('device_archive.load_timeout', '读取设备档案超时')
  if (['BACKEND_CONNECTION_INTERRUPTED', 'BACKEND_RESTARTED', 'CONNECTION_RESET'].includes(detail.code)) {
    return t('device_archive.load_offline', '无法连接设备档案服务')
  }
  return t('device_archive.load_failed', '设备档案列表加载失败')
})
const pageSize = 30
let search = ''
let requestedPage = 1

function load(page = 1): Promise<void> {
  requestedPage = page
  const query = { search, page, page_size: pageSize, work_scope_status: 'all' as const }
  return requestPage(JSON.stringify(query), signal => listDevices(query, signal))
}

function submitSearch(): void {
  search = searchInput.value.trim()
  void load()
}

function reloadSite(): void {
  clear()
  void load()
}

onMounted(() => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, reloadSite)
  void load()
})
onUnmounted(() => {
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, reloadSite)
})
</script>

<template>
  <section class="device-archive-list">
    <h1>{{ t('nav.device-archives', '设备档案') }}</h1>
    <form class="archive-search" @submit.prevent="submitSearch">
      <el-input v-model="searchInput" :prefix-icon="Search" clearable :aria-label="t('device_archive.search', '搜索设备')" :placeholder="t('device_archive.search', '搜索设备')" @clear="submitSearch" />
      <el-button native-type="submit">{{ t('device_archive.search_action', '搜索') }}</el-button>
    </form>
    <el-alert v-if="state === 'ERROR'" type="error" :closable="false" :title="loadErrorTitle">
      <el-button size="small" @click="load(requestedPage)">{{ t('common.retry', '重试') }}</el-button>
    </el-alert>
    <el-skeleton v-if="showSkeleton" :rows="6" />
    <el-table v-if="result" v-loading="state === 'REFRESHING'" :data="result.items" row-key="device_uuid" height="100%" :empty-text="t('device_archive.empty', '没有匹配的设备')">
      <el-table-column prop="name" :label="t('device_archive.name', '设备名称')" min-width="180" show-overflow-tooltip>
        <template #default="{ row }">
          <RouterLink :to="{ name: 'device-detail', params: { deviceId: row.device_uuid } }">{{ row.name || row.primary_address || row.device_uuid }}</RouterLink>
        </template>
      </el-table-column>
      <el-table-column prop="primary_address" :label="t('device_archive.address', '管理 IP')" min-width="140" show-overflow-tooltip />
      <el-table-column prop="group_name" :label="t('device_archive.group', '分组')" min-width="120" show-overflow-tooltip />
      <el-table-column label="操作" width="120">
        <template #default="{ row }">
          <RouterLink :to="{ name: 'device-detail', params: { deviceId: row.device_uuid } }">打开档案</RouterLink>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="result" :current-page="result.page" :page-size="pageSize" :total="result.total" layout="prev, pager, next" @current-change="load" />
  </section>
</template>

<style scoped>
.device-archive-list { display: flex; flex-direction: column; gap: 12px; min-width: 0; height: 100%; }
.device-archive-list h1 { margin: 0; }
.archive-search { display: flex; gap: 8px; width: min(380px, 100%); }
.device-archive-list :deep(.el-table) { flex: 1; min-height: 160px; }
</style>
