<script lang="ts">
import type { DeviceGroup, DeviceListSortField, DevicePage } from '../../types/deviceManagement'

const defaultQuery = () => ({ group: '', search: '', page: 1, sortBy: 'default' as DeviceListSortField, sortOrder: 'asc' as 'asc' | 'desc' })
let savedQuery: { site: string; query: ReturnType<typeof defaultQuery> } | undefined
</script>

<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { Refresh, Search } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { getDeviceGroupTotals, listDeviceGroups, listDevices } from '../../api/deviceManagement'
import { apiErrorDetail } from '../../api/client'
import { isFeatureEnabled } from '../../features'
import { t } from '../../i18n/runtime'
import { usePageLoad } from '../../composables/usePageLoad'
import { activeSiteContext } from '../../stores/siteContext'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'
import DeviceGroupPanel from './DeviceGroupPanel.vue'

const router = useRouter()
const siteKey = () => activeSiteContext.value?.siteId || ''
let site = siteKey()
const query = reactive(savedQuery?.site === site ? { ...savedQuery.query } : defaultQuery())
const searchInput = ref(query.search)
const { data: result, state, error, showSkeleton, load: requestPage, clear } = usePageLoad<DevicePage>(page => !page.items.length)
const stats = usePageLoad<{ groups: DeviceGroup[]; totals: Awaited<ReturnType<typeof getDeviceGroupTotals>> }>(() => false)
const { data: groupData, state: groupState } = stats
const selection = computed(() => query.group ? [query.group] : [])
watch(query, () => {
  savedQuery = { site: siteKey(), query: { ...query } }
})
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
let loadVersion = 0

async function load(page = query.page): Promise<void> {
  const version = ++loadVersion
  query.page = page
  const params = {
    search: query.search, page, page_size: pageSize, work_scope_status: 'all' as const,
    group_values: selection.value, sort_by: query.sortBy, sort_order: query.sortOrder,
  }
  await requestPage(JSON.stringify([site, params]), signal => listDevices(params, signal))
  if (state.value !== 'SUCCESS' && state.value !== 'EMPTY') return
  const current = result.value
  if (!current || version !== loadVersion) return
  if (query.group && query.group !== '__ungrouped__' && !current.groups.some(group => String(group.id) === query.group)) {
    selectGroup([])
  } else {
    query.page = current.page
  }
}

function loadGroups(): Promise<void> {
  return stats.load(site, async signal => {
    const [groups, totals] = await Promise.all([listDeviceGroups(signal), getDeviceGroupTotals(signal)])
    return { groups, totals }
  })
}

function refresh(): void {
  void loadGroups()
  void load()
}

function selectGroup(groups: string[]): void {
  const group = groups[0] || ''
  if (query.group === group) return
  query.group = group
  clear()
  void load(1)
}

function submitSearch(): void {
  const search = searchInput.value.trim()
  if (query.search === search) return
  query.search = search
  clear()
  void load(1)
}

function sort({ prop, order }: { prop: 'name' | 'primary_address' | 'device_type'; order: 'ascending' | 'descending' | null }): void {
  const sortBy = order ? prop : 'default'
  const sortOrder = order === 'descending' ? 'desc' : 'asc'
  if (query.sortBy === sortBy && query.sortOrder === sortOrder) return
  query.sortBy = sortBy
  query.sortOrder = sortOrder
  void load(1)
}

function reloadSite(): void {
  site = siteKey()
  Object.assign(query, defaultQuery())
  searchInput.value = ''
  clear()
  stats.clear()
  refresh()
}

onActivated(() => { if (state.value !== 'LOADING') refresh() })
onMounted(() => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, reloadSite)
  refresh()
})
onBeforeUnmount(() => {
  loadVersion++
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, reloadSite)
})
</script>

<template>
  <section class="device-archive-list">
    <div class="archive-heading">
      <h1>{{ t('nav.device-archives', '设备档案') }}</h1>
      <el-button :icon="Refresh" @click="refresh">{{ t('common.refresh', '刷新') }}</el-button>
    </div>
    <div class="archive-workspace">
      <DeviceGroupPanel
        :groups="groupData?.groups ?? []" :counts="groupData?.groups ?? []" :totals="groupData?.totals" :selection="selection"
        :manage-disabled="!isFeatureEnabled('capability.devices.write')" @select="selectGroup"
        @manage="router.push({ name: 'device-management', query: { action: 'manage-groups' } })"
      >
        <el-alert v-if="groupState === 'ERROR'" type="error" :closable="false" :title="t('device_groups.load_failed', '分组加载失败')">
          <el-button link @click="loadGroups">{{ t('common.retry', '重试') }}</el-button>
        </el-alert>
      </DeviceGroupPanel>
      <div class="archive-main" :data-state="state.toLowerCase()" :aria-busy="state === 'LOADING' || state === 'REFRESHING'">
    <form class="archive-search" @submit.prevent="submitSearch">
      <el-input v-model="searchInput" :prefix-icon="Search" clearable :aria-label="t('device_groups.search_inventory', '搜索设备名称或管理 IP')" :placeholder="t('device_groups.search_inventory', '搜索设备名称或管理 IP')" @clear="submitSearch" />
      <el-button native-type="submit">{{ t('device_archive.search_action', '搜索') }}</el-button>
    </form>
    <el-alert v-if="state === 'ERROR'" type="error" :closable="false" :title="loadErrorTitle">
      <el-button size="small" @click="load()">{{ t('common.retry', '重试') }}</el-button>
    </el-alert>
    <el-skeleton v-if="showSkeleton" :rows="6" aria-busy="true" />
    <el-table v-if="result" v-loading="state === 'REFRESHING'" :data="result.items" row-key="device_uuid" height="100%" :empty-text="t('device_archive.empty', '没有匹配的设备')" :default-sort="query.sortBy === 'default' ? undefined : { prop: query.sortBy, order: query.sortOrder === 'asc' ? 'ascending' : 'descending' }" @sort-change="sort">
      <el-table-column prop="name" sortable="custom" :label="t('device_archive.name', '设备名称')" min-width="180" show-overflow-tooltip>
        <template #default="{ row }">
          <RouterLink :to="{ name: 'device-detail', params: { deviceId: row.device_uuid } }">{{ row.name || row.primary_address || row.device_uuid }}</RouterLink>
        </template>
      </el-table-column>
      <el-table-column prop="primary_address" sortable="custom" :label="t('device_archive.address', '管理 IP')" min-width="140" show-overflow-tooltip />
      <el-table-column :label="t('device_archive.group', '设备分组')" min-width="140" show-overflow-tooltip>
        <template #default="{ row }">{{ row.group_id == null ? t('device_groups.ungrouped', '未分组') : row.group_name }}</template>
      </el-table-column>
      <el-table-column :label="t('device_archive.vendor', '厂商')" min-width="120" show-overflow-tooltip>
        <template #default="{ row }">
          {{ row.vendor_label || row.device_vendor || '—' }}
        </template>
      </el-table-column>
      <el-table-column prop="device_type" sortable="custom" :label="t('device_archive.type', '设备类型')" min-width="120" show-overflow-tooltip />
      <el-table-column :label="t('device_archive.connection', '连接状态')" min-width="120">
        <template #default="{ row }">{{ row.connection_status === 'REACHABLE' ? t('device_archive.reachable', '可达') : row.connection_status === 'UNREACHABLE' ? t('device_archive.unreachable', '不可达') : '—' }}</template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="result" :current-page="result.page" :page-size="pageSize" :total="result.total" layout="prev, pager, next" @current-change="load" />
      </div>
    </div>
  </section>
</template>

<style scoped>
.device-archive-list { display: flex; flex-direction: column; gap: 12px; min-width: 0; height: 100%; }
.device-archive-list h1 { margin: 0; }
.archive-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.archive-workspace { display: flex; flex: 1; min-height: 0; gap: 12px; }
.archive-main { display: flex; flex: 1; flex-direction: column; min-width: 0; gap: 12px; }
.archive-search { display: flex; gap: 8px; width: min(380px, 100%); }
.device-archive-list :deep(.el-table) { flex: 1; min-height: 160px; }
@media (max-width: 760px) { .archive-workspace { flex-direction: column; } }
</style>
