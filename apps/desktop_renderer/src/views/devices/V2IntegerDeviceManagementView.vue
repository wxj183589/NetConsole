<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { apiErrorDetail } from '../../api/client'
import {
  listIntegerCatalogDevices, listIntegerCatalogOrganizations,
  type IntegerCatalogDevice, type IntegerCatalogOrganization, type IntegerWireId,
} from '../../api/v2IntegerCatalog'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import { activeSiteContext } from '../../stores/siteContext'

interface IntegerDeviceRow {
  device_id: string
  name: string
  kind: string
  org_id: string
  state: string
}

const props = defineProps<{ expectedSiteId: string; expectedLaunchId: string; persistentReadOnly?: boolean }>()
const rows = ref<IntegerDeviceRow[]>([])
const nextCursor = ref<IntegerWireId | null>(null)
const pageSize = 100
const loading = ref(true)
const loaded = ref(false)
const error = ref('')
const siteName = ref('')
const siteId = ref('')
const organizations = ref<IntegerCatalogOrganization[]>([])
const nextOrganization = ref<IntegerWireId | null>(null)
const organizationError = ref('')
const organizationLoading = ref(false)
let organizationRequest: AbortController | undefined
let requestGeneration = 0
let requestController: AbortController | undefined

const columns: NcTableColumn<IntegerDeviceRow>[] = [
  { key: 'device_id', label: '设备 ID', valueType: 'text', minWidth: 180, stretch: 'none' },
  { key: 'name', label: '设备名称', valueType: 'name', minWidth: 220, stretch: 'priority' },
  { key: 'kind', label: '类型', valueType: 'text', minWidth: 140, stretch: 'normal' },
  { key: 'org_id', label: '组织 ID', valueType: 'text', minWidth: 180, stretch: 'none' },
  { key: 'state', label: '状态', valueType: 'status', width: 120, stretch: 'none' },
]

const emptyText = computed(() => loaded.value ? '当前局点暂无设备' : '')

function asWireId(value: IntegerWireId | null): string {
  return value == null ? '' : String(value)
}

function toRow(item: IntegerCatalogDevice): IntegerDeviceRow {
  return {
    device_id: asWireId(item.device_id),
    name: item.name,
    kind: item.kind,
    org_id: asWireId(item.org_id),
    state: item.retired ? '已退役' : '当前',
  }
}

async function load(afterId?: IntegerWireId): Promise<void> {
  const generation = ++requestGeneration
  requestController?.abort()
  const controller = new AbortController()
  requestController = controller
  loading.value = true
  error.value = ''

  try {
    const requestedSiteId = props.expectedSiteId
    const requestedLaunchId = props.expectedLaunchId
    const page = await listIntegerCatalogDevices(requestedSiteId, {
      limit: pageSize,
      ...(afterId === undefined ? {} : { afterId }),
      signal: controller.signal,
    })
    if (
      generation !== requestGeneration || controller.signal.aborted
      || props.expectedSiteId !== requestedSiteId || props.expectedLaunchId !== requestedLaunchId
    ) return
    if (String(page.site_id) !== requestedSiteId || page.launch_id !== requestedLaunchId) {
      throw new Error('设备目录绑定与当前局点不匹配')
    }
    siteId.value = requestedSiteId
    const context = activeSiteContext.value
    siteName.value = context?.siteId === requestedSiteId ? context.displayName || requestedSiteId : requestedSiteId
    rows.value = page.items.map(toRow)
    nextCursor.value = page.has_more ? page.next_cursor : null
    loaded.value = true
  } catch (cause) {
    if (generation !== requestGeneration || controller.signal.aborted) return
    const detail = apiErrorDetail(cause)
    error.value = detail.status === 409 ? '局点已切换，请重新加载设备目录' : detail.message
  } finally {
    if (generation === requestGeneration) loading.value = false
  }
}

async function loadOrganizations(afterId?: IntegerWireId): Promise<void> {
  if (!props.persistentReadOnly) return
  organizationRequest?.abort()
  const request = new AbortController()
  organizationRequest = request
  organizationLoading.value = true
  organizationError.value = ''
  const selectedSite = props.expectedSiteId
  const selectedLaunch = props.expectedLaunchId
  try {
    const result = await listIntegerCatalogOrganizations(selectedSite, {
      ...(afterId === undefined ? {} : { afterId }), signal: request.signal,
    })
    if (request.signal.aborted || props.expectedSiteId !== selectedSite || props.expectedLaunchId !== selectedLaunch) return
    if (String(result.site_id) !== selectedSite || result.launch_id !== selectedLaunch) {
      throw new Error('组织目录绑定与当前局点不匹配')
    }
    organizations.value = result.items
    nextOrganization.value = result.has_more ? result.next_cursor : null
  } catch (cause) {
    if (!request.signal.aborted) organizationError.value = apiErrorDetail(cause).message
  } finally {
    if (organizationRequest === request) organizationLoading.value = false
  }
}

function loadNextOrganization(): void {
  if (nextOrganization.value !== null) void loadOrganizations(nextOrganization.value)
}

function reset(): void {
  rows.value = []
  loaded.value = false
  nextCursor.value = null
  siteId.value = ''
  siteName.value = ''
  organizationRequest?.abort()
  organizations.value = []
  nextOrganization.value = null
  organizationError.value = ''
  void load()
  void loadOrganizations()
}

function loadNext(): void {
  if (nextCursor.value !== null) void load(nextCursor.value)
}

onMounted(reset)
watch(() => [props.expectedSiteId, props.expectedLaunchId, props.persistentReadOnly], reset)
onBeforeUnmount(() => {
  requestGeneration += 1
  requestController?.abort()
  organizationRequest?.abort()
})
</script>

<template>
  <section class="v2-integer-device-management" data-testid="v2-integer-device-management">
    <header class="heading">
      <div>
        <h1>设备管理</h1>
        <span v-if="persistentReadOnly" class="site">NetConsole V2 · 只读</span>
        <span v-if="siteName" class="site">{{ siteName }} · {{ siteId }}</span>
      </div>
    </header>
    <details v-if="persistentReadOnly" class="catalog-organizations">
      <summary>组织结构（只读）</summary>
      <el-alert v-if="organizationError" :title="organizationError" type="error" :closable="false" />
      <ul v-else>
        <li v-for="organization in organizations" :key="String(organization.org_id)">
          {{ organization.name }} · {{ organization.kind }} · {{ organization.org_id }}
          <span v-if="organization.parent_org_id !== null">（上级 {{ organization.parent_org_id }}）</span>
        </li>
      </ul>
      <el-button v-if="nextOrganization !== null" :loading="organizationLoading" @click="loadNextOrganization">下一页</el-button>
    </details>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <div v-else v-loading="loading && loaded" class="table-host">
      <el-skeleton v-if="loading && !loaded" :rows="6" animated />
      <el-empty v-else-if="!rows.length" :description="emptyText" />
      <NcDataTable
        v-else
        table-id="v2-integer-device-catalog"
        route-key="/network/devices"
        :data="rows"
        :columns="columns"
        row-key="device_id"
        height="100%"
        :show-column-settings="false"
      />
    </div>
    <div v-if="loaded" class="catalog-pagination">
      <button type="button" :disabled="loading" @click="reset">返回首页</button>
      <button v-if="nextCursor !== null" type="button" :disabled="loading" @click="loadNext">下一页</button>
    </div>
  </section>
</template>

<style scoped>
.v2-integer-device-management { display: flex; flex-direction: column; width: 100%; height: 100%; min-width: 0; min-height: 0; gap: 16px; }
.heading { display: flex; align-items: center; justify-content: space-between; min-height: 44px; }
.heading h1 { margin: 0; }
.site { color: var(--nc-text-muted); font-size: 13px; }
.catalog-pagination { display: flex; gap: 8px; }
.table-host { display: flex; flex: 1; min-height: 0; flex-direction: column; }
.table-host :deep(.nc-data-table) { flex: 1; min-height: 0; }
</style>
