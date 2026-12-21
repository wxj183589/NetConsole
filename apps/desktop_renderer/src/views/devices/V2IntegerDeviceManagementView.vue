<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { apiErrorDetail } from '../../api/client'
import { listIntegerCatalogDevices, type IntegerCatalogDevice, type IntegerWireId } from '../../api/v2IntegerCatalog'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import { activeSiteContext, refreshSiteContext } from '../../stores/siteContext'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

interface IntegerDeviceRow {
  device_id: string
  name: string
  kind: string
  org_id: string
  state: string
}

const rows = ref<IntegerDeviceRow[]>([])
const loading = ref(true)
const loaded = ref(false)
const error = ref('')
const siteName = ref('')
const siteId = ref('')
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

async function load(): Promise<void> {
  const generation = ++requestGeneration
  requestController?.abort()
  const controller = new AbortController()
  requestController = controller
  loading.value = true
  error.value = ''

  try {
    const context = activeSiteContext.value || await refreshSiteContext()
    const requestedSiteId = String(context?.siteId || '').trim()
    if (!requestedSiteId) throw new Error('V2 整数运行时未提供局点')
    const page = await listIntegerCatalogDevices(requestedSiteId, { signal: controller.signal })
    if (
      generation !== requestGeneration
      || controller.signal.aborted
      || String(activeSiteContext.value?.siteId || requestedSiteId) !== requestedSiteId
      || String(page.site_id) !== requestedSiteId
    ) return
    siteId.value = requestedSiteId
    siteName.value = context?.displayName || requestedSiteId
    rows.value = page.items.map(toRow)
    loaded.value = true
  } catch (cause) {
    if (generation !== requestGeneration || controller.signal.aborted) return
    const detail = apiErrorDetail(cause)
    error.value = detail.status === 409 ? '局点已切换，请重新加载设备目录' : detail.message
  } finally {
    if (generation === requestGeneration) loading.value = false
  }
}

function handleSiteContextChanged(): void {
  rows.value = []
  loaded.value = false
  siteId.value = ''
  siteName.value = ''
  void load()
}

onMounted(() => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  void load()
})

onBeforeUnmount(() => {
  requestGeneration += 1
  requestController?.abort()
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
})
</script>

<template>
  <section class="v2-integer-device-management" data-testid="v2-integer-device-management">
    <header class="heading">
      <div>
        <h1>设备管理</h1>
        <span v-if="siteName" class="site">{{ siteName }} · {{ siteId }}</span>
      </div>
    </header>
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
  </section>
</template>

<style scoped>
.v2-integer-device-management { display: flex; flex-direction: column; width: 100%; height: 100%; min-width: 0; min-height: 0; gap: 16px; }
.heading { display: flex; align-items: center; justify-content: space-between; min-height: 44px; }
.heading h1 { margin: 0; }
.site { color: var(--nc-text-muted); font-size: 13px; }
.table-host { display: flex; flex: 1; min-height: 0; flex-direction: column; }
.table-host :deep(.nc-data-table) { flex: 1; min-height: 0; }
</style>
