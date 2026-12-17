<script setup lang="ts">
import { t } from '../../i18n/runtime'
import { computed, ref, watch } from 'vue'
import { useGroundContext } from './useGroundUnattended'
import type { GroundSyslogRecord } from '../../types/groundUnattended'
import type { GroundSyslogTableKey } from './groundSyslogPresentation'
import V2QueryToolbar from '../../components/workspace/V2QueryToolbar.vue'
import V2StatusStrip, { type V2StatusStripItem } from '../../components/workspace/V2StatusStrip.vue'
import V2VirtualDataList from '../../components/workspace/V2VirtualDataList.vue'
const { Delete, Refresh, NcDataTable, NcMultiValueFilter, NcLogWorkspace, groundEventLabel, groundSourceLabel, groundStatusLabel, health, syslogRecords, syslogCategoryPages, syslogCategoryRevision, syslogTotal, syslogLoading, syslogAutoRefresh, syslogDiagnostics, syslogTotalExact, syslogBackendState, syslogRequestId, syslogLastAttemptAt, syslogFailureCount, syslogErrorCode, selectedSyslogRecords, syslogAdvancedFiltersOpen, syslogDeleteDerived, syslogDeleteLoading, syslogTimeRange, syslogFilter, syslogIssue, historicalRun, syslogDeleteBlocked, syslogAdvancedFilterCount, syslogHasActiveFilters, syslogColumns, loadSyslog, resetSyslogCategoryPages, openBackendLogs, showSyslogRecord, syslogRowKey, deleteSyslog } = useGroundContext()
const { syslogStatistics, syslogSortOrder } = useGroundContext()
const syslogViewMode = ref<'table' | 'stream'>('table')
const selectedByTable = new Map<GroundSyslogTableKey, GroundSyslogRecord[]>()
const syslogTableDefinitions: Array<{ key: GroundSyslogTableKey; title: string; fields: string[] }> = [
  { key: 'active-link-switch', title: 'WMESH 主链路切换', fields: ['receive_time', 'device_time', 'train_no', 'mr_name', 'source_ip', 'system_name', 'previous_peer_name', 'previous_rssi', 'peer_name', 'rssi', 'parsed_details', 'reason_text', 'identity_status'] },
  { key: 'link-down', title: 'WMESH Link Down', fields: ['receive_time', 'device_time', 'train_no', 'mr_name', 'source_ip', 'system_name', 'peer_name', 'rssi', 'reason_text', 'identity_status'] },
  { key: 'link-up', title: 'WMESH Link Up', fields: ['receive_time', 'device_time', 'train_no', 'mr_name', 'source_ip', 'system_name', 'peer_name', 'rssi', 'identity_status'] },
  { key: 'other', title: '其他 Syslog', fields: ['receive_time', 'device_time', 'train_no', 'mr_name', 'source_ip', 'system_name', 'event_type', 'identity_status'] },
]
const columnsForTable = (fields: string[]) => syslogColumns.filter((column) => ['selection', 'actions'].includes(String(column.key)) || fields.includes(String(column.key))).map((column) => fields.includes(String(column.key)) ? { ...column, visible: true } : column)
const syslogTables = computed(() => syslogTableDefinitions.map((definition) => ({
  ...definition,
  page: syslogCategoryPages[definition.key],
  columns: columnsForTable(definition.fields),
})))
function handleTableSelection(key: GroundSyslogTableKey, rows: GroundSyslogRecord[]): void {
  selectedByTable.set(key, rows)
  selectedSyslogRecords.value = [...selectedByTable.values()].flat()
}
watch(syslogCategoryRevision, () => {
  selectedByTable.clear()
  selectedSyslogRecords.value = []
})
const cards = computed(() => [
  ['today_received', '今日接收日志（登记）'], ['active_files', '活动文件'],
  ['parse_failed_files', '解析失败文件'], ['raw_missing_files', '原始数据缺失（登记）'],
  ['wmesh_events', 'WMESH 事件'], ['data_status', '数据状态'],
].map(([key, label]) => ({ key, label: t(`ground.syslog.stat_${key}`, label), value: syslogStatistics?.value?.[key] ?? '—' })))
const statusItems = computed<V2StatusStripItem[]>(() => cards.value.map((card) => ({
  label: card.label,
  value: card.key === 'data_status' ? groundStatusLabel(String(card.value)) : card.value,
  tone: ['parse_failed_files', 'raw_missing_files'].includes(card.key) && Number(card.value) > 0 ? 'danger' : 'default',
})))
function sortChanged({ order }: { order: string | null }) {
  syslogSortOrder.value = order === 'ascending' ? 'asc' : 'desc'
  syslogFilter.page = 1
  resetSyslogCategoryPages()
  void loadSyslog()
}

function changeCategoryPage(): void {
  void loadSyslog()
}

function changeCategoryPageSize(page: { page: number }): void {
  page.page = 1
  void loadSyslog()
}
</script>

<template>
<section class="ground-subpage">
        <V2StatusStrip :items="statusItems" aria-label="Syslog 统计" />
        <p class="statistics-note">{{ t('ground.syslog.index_scope', '统计范围：所选运行的登记索引，不受列表筛选影响；跨日文件的今日条数显示为空。文件缺失统计不代替磁盘完整性校验。') }}</p>
        <NcLogWorkspace :loading="syslogLoading">
          <template #header>
            <V2QueryToolbar label="Syslog 查询工具栏" :busy="syslogLoading" class="syslog-common-filters" @submit="syslogFilter.page = 1; resetSyslogCategoryPages(); loadSyslog()">
              <el-input v-model="syslogFilter.trainId" clearable :placeholder="t('ground.train_id', '列车 ID')" />
              <el-input v-model="syslogFilter.mrName" clearable :placeholder="t('ground.v2.mr_name', 'MR 设备名称')" />
              <NcMultiValueFilter v-model="syslogFilter.mrRole" :options="['CT', 'CW']" placeholder="CT/CW" />
              <el-input v-model="syslogFilter.sourceIp" clearable :placeholder="t('ground.v2.source_ip', '来源 IP')" />
              <NcMultiValueFilter v-model="syslogFilter.eventType" :options="['MESH_LINKUP', 'MESH_LINKDOWN', 'MESH_ACTIVELINK_SWITCH', 'IFNET_PHY_UPDOWN', 'CFGMAN_CFGCHANGED']" :labels="Object.fromEntries(['MESH_LINKUP', 'MESH_LINKDOWN', 'MESH_ACTIVELINK_SWITCH', 'IFNET_PHY_UPDOWN', 'CFGMAN_CFGCHANGED'].map((value) => [value, groundEventLabel(value)]))" :placeholder="t('ground.v2.raw_event', '原始事件')" />
              <el-input v-model="syslogFilter.peerName" clearable :placeholder="t('ground.v2.ap_name_mac', 'AP 名称或 MAC')" />
              <el-date-picker v-model="syslogTimeRange" type="datetimerange" :start-placeholder="t('ground.v2.syslog_start_time', '开始时间')" :end-placeholder="t('ground.v2.syslog_end_time', '结束时间')" />
              <template #actions>
                <el-button @click="syslogAdvancedFiltersOpen = !syslogAdvancedFiltersOpen">{{ t('ground.v2.syslog_advanced_count', '高级筛选（{count} 个条件）').replace('{count}', String(syslogAdvancedFilterCount)) }}</el-button>
                <el-checkbox v-model="syslogAutoRefresh">{{ t('ground.v2.auto_refresh', '自动刷新') }}{{ historicalRun ? t('ground.syslog.auto_refresh_30', '（30 秒）') : '' }}</el-checkbox>
                <el-button-group size="small"><el-button :type="syslogViewMode === 'table' ? 'primary' : 'default'" @click="syslogViewMode = 'table'">表格</el-button><el-button :type="syslogViewMode === 'stream' ? 'primary' : 'default'" @click="syslogViewMode = 'stream'">流式列表</el-button></el-button-group>
                <el-button type="primary" :icon="Refresh" :loading="syslogLoading" native-type="submit">{{ t('ground.v2.query', '查询') }}</el-button>
              </template>
            </V2QueryToolbar>
            <el-collapse-transition>
              <div v-show="syslogAdvancedFiltersOpen" class="toolbar log-filter-grid syslog-advanced-filters">
                <el-input v-model="syslogFilter.systemName" clearable placeholder="system_name" />
                <el-input v-model="syslogFilter.facility" clearable placeholder="Facility" />
                <NcMultiValueFilter v-model="syslogFilter.severity" :options="['info', 'warning', 'error']" :labels="{ info: t('ground.v2.syslog_info', '提示'), warning: t('ground.v2.syslog_warning', '警告'), error: t('ground.v2.syslog_error', '错误') }" :placeholder="t('ground.v2.severity', '严重级别')" />
                <NcMultiValueFilter v-model="syslogFilter.identityStatus" :options="['VERIFIED', 'UNIDENTIFIED', 'IDENTITY_CONFLICT']" :labels="{ VERIFIED: t('ground.v2.syslog_verified', '身份已确认'), UNIDENTIFIED: t('ground.v2.syslog_unidentified', '来源未识别'), IDENTITY_CONFLICT: t('ground.v2.syslog_identity_conflict', '身份冲突') }" :placeholder="t('ground.v2.identity_state', '身份状态')" />
                <NcMultiValueFilter v-model="syslogFilter.eventFamily" :options="['WMESH', 'IFNET', 'CFGMAN']" :placeholder="t('ground.v2.event_family', '事件族')" />
                <NcMultiValueFilter v-model="syslogFilter.commandSource" :options="['snmp', 'cli', 'netconf']" :labels="{ snmp: 'SNMP', cli: 'CLI', netconf: 'NETCONF' }" :placeholder="t('ground.v2.control_source', '控制来源')" />
                <NcMultiValueFilter v-model="syslogFilter.physicalState" :options="['UP', 'DOWN']" :labels="{ UP: t('ground.v2.syslog_up', '开启'), DOWN: t('ground.v2.syslog_down', '关闭') }" :placeholder="t('ground.v2.radio_state', '射频状态')" />
                <NcMultiValueFilter v-model="syslogFilter.correlationStatus" :options="['CORRELATED', 'UNCORRELATED']" :labels="{ CORRELATED: t('ground.v2.syslog_correlated', '已关联'), UNCORRELATED: t('ground.v2.syslog_uncorrelated', '未关联') }" :placeholder="t('ground.v2.association_state', '关联状态')" />
                <NcMultiValueFilter v-model="syslogFilter.correlationConfidence" :options="['HIGH', 'MEDIUM']" :labels="{ HIGH: t('ground.v2.syslog_confidence_high', '高置信度'), MEDIUM: t('ground.v2.syslog_confidence_medium', '中置信度') }" :placeholder="t('ground.v2.association_confidence', '关联置信度')" />
                <NcMultiValueFilter v-model="syslogFilter.dataSource" :options="['ACTIVE', 'ARCHIVE']" :labels="{ ACTIVE: t('ground.v2.syslog_active_raw', '活动原始文件'), ARCHIVE: t('ground.v2.syslog_ready_archive', 'READY 归档') }" :placeholder="t('ground.v2.source', '数据来源')" />
                <el-input v-model="syslogFilter.keyword" clearable :placeholder="t('ground.v2.raw_keyword', '原始内容关键字')" />
              </div>
            </el-collapse-transition>
          </template>
          <template #summary>
            <section v-if="syslogIssue" class="syslog-failure">
          <el-alert
            :title="t('ground.syslog.failure_title', 'Syslog 日志暂时无法加载')"
            :description="syslogIssue.message"
            type="error"
            :closable="false"
            show-icon
          />
          <div class="coverage-strip">
            <span>{{ t('ground.syslog.backend_status', 'Backend 状态') }} <b>{{ groundStatusLabel(syslogBackendState) }}</b></span>
            <span>{{ t('ground.syslog.error_type', '错误类型') }} <b>{{ syslogErrorCode || 'UNKNOWN_ERROR' }}</b></span>
            <span>{{ t('ground.syslog.failure_count', '失败次数') }} <b>{{ syslogFailureCount }}</b></span>
            <span>{{ t('ground.syslog.last_attempt', '最近尝试') }} <b>{{ syslogLastAttemptAt || '—' }}</b></span>
            <span v-if="syslogRequestId">{{ t('ground.syslog.request_id', '请求编号') }} <b>{{ syslogRequestId }}</b></span>
          </div>
          <div class="row-actions">
            <el-button :icon="Refresh" :loading="syslogLoading" type="primary" @click="loadSyslog()">{{ t('ground.syslog.retry', '重新查询') }}</el-button>
            <el-button @click="openBackendLogs">{{ t('ground.syslog.open_backend_logs', '查看 Backend 日志') }}</el-button>
          </div>
            </section>
            <el-alert
              v-else-if="syslogDiagnostics?.truncated"
              :title="t('ground.syslog.truncated', '日志量较大，本次已返回最近的数据。请设置时间范围或增加筛选条件。')"
              type="warning"
              :closable="false"
              show-icon
            />
            <div v-if="syslogDiagnostics" class="coverage-strip">
              <span>{{ t('ground.v2.source', '数据来源') }} <b>{{ groundSourceLabel(syslogDiagnostics.source_kind) }}</b></span>
              <span>{{ t('ground.v2.availability', '可用性') }} <b>{{ groundStatusLabel(syslogDiagnostics.data_availability) }}</b></span>
              <span>{{ t('ground.v2.scanned_files', '扫描文件') }} <b>{{ syslogDiagnostics.files_scanned }}</b></span>
              <span>{{ t('ground.v2.scanned_records', '扫描记录') }} <b>{{ syslogDiagnostics.records_scanned }}</b></span>
              <span>{{ t('ground.v2.matching_records', '匹配记录') }} <b>{{ syslogTotal }}{{ syslogTotalExact ? '' : '+' }}</b></span>
              <span>{{ t('ground.v2.receiver', '接收器') }} <b>{{ health?.udp_running ? t('ground.v2.syslog_listening', '正在监听') : t('ground.v2.syslog_not_listening', '未监听') }}</b></span>
              <span v-if="syslogDiagnostics.no_data_reason">{{ groundStatusLabel(syslogDiagnostics.no_data_reason) }}</span>
            </div>
          </template>
          <template #actions>
            <div class="syslog-bulk-actions">
              <span>{{ t('ground.v2.syslog_selected_count', '已选择 {count} 条（表头复选框可全选当前页）').replace('{count}', String(selectedSyslogRecords.length)) }}</span>
              <el-checkbox v-model="syslogDeleteDerived">{{ t('ground.v2.also_delete_derived', '同时删除派生 WMESH/时间轴事件') }}</el-checkbox>
              <el-button :icon="Delete" :loading="syslogDeleteLoading" :disabled="syslogDeleteBlocked || !selectedSyslogRecords.length" @click="deleteSyslog('SELECTED')">{{ t('ground.v2.delete_selected', '删除选中日志') }}</el-button>
              <el-button :icon="Delete" :loading="syslogDeleteLoading" :disabled="syslogDeleteBlocked || !syslogHasActiveFilters" @click="deleteSyslog('FILTERED')">{{ t('ground.v2.delete_filtered', '删除当前筛选范围') }}</el-button>
              <el-button type="danger" plain :icon="Delete" :loading="syslogDeleteLoading" :disabled="syslogDeleteBlocked" @click="deleteSyslog('RUN_ALL')">{{ t('ground.v2.delete_run_syslog', '删除当前运行全部 Syslog') }}</el-button>
              <span v-if="syslogDeleteBlocked" class="muted">{{ t('ground.v2.delete_prohibited', '活动运行、ERROR 状态、OPEN 文件与最终化阶段禁止删除') }}</span>
            </div>
          </template>
          <template v-if="syslogViewMode === 'table'">
            <section v-for="table in syslogTables" :key="table.key" class="syslog-category-table">
              <header><h3>{{ table.title }}</h3><span>{{ table.page.total }}{{ table.page.totalExact ? '' : '+' }} 条</span></header>
              <NcDataTable
                :data="table.page.items"
                :columns="table.columns"
                :table-id="`ground-syslog:v2:${table.key}`"
                route-key="rail-ground-unattended"
                :row-key="syslogRowKey"
                max-height="300"
                compact
                @selection-change="(rows) => handleTableSelection(table.key, rows)"
                @row-click="showSyslogRecord"
                @sort-change="sortChanged"
              >
                <template #cell-actions="{ row }"><el-button size="small" text type="primary" @click="showSyslogRecord(row)">{{ t('ground.details', '详情') }}</el-button></template>
              </NcDataTable>
              <el-pagination
                v-model:current-page="table.page.page"
                v-model:page-size="table.page.pageSize"
                :total="table.page.total"
                :page-sizes="[50, 100, 200, 500]"
                layout="total, sizes, prev, pager, next"
                @current-change="changeCategoryPage"
                @size-change="changeCategoryPageSize(table.page)"
              />
            </section>
          </template>
          <V2VirtualDataList
            v-else
            :items="syslogRecords"
            row-key="record_id"
            :row-height="72"
            height="100%"
            empty-text="当前筛选没有 Syslog 记录"
            @row-click="(row) => showSyslogRecord(row)"
          >
            <template #default="{ row }">
              <div class="syslog-stream-row">
                <time>{{ row.receive_time || '—' }}</time>
                <el-tag size="small" :type="row.severity === 'error' ? 'danger' : row.severity === 'warning' ? 'warning' : 'info'">{{ groundStatusLabel(row.severity) }}</el-tag>
                <strong>{{ row.mr_name || row.source_ip || '未识别设备' }}</strong>
                <span>{{ groundEventLabel(row.event_type) }}</span>
                <small>{{ row.raw_text || '—' }}</small>
              </div>
            </template>
          </V2VirtualDataList>
          <template v-if="syslogViewMode === 'stream'" #pagination>
            <el-pagination
              v-model:current-page="syslogFilter.page"
              v-model:page-size="syslogFilter.pageSize"
              :total="syslogTotal"
              :page-sizes="[50, 100, 200, 500]"
              layout="total, sizes, prev, pager, next"
              @current-change="loadSyslog"
              @size-change="syslogFilter.page = 1; loadSyslog()"
            />
          </template>
        </NcLogWorkspace>

</section>
</template>

<style scoped src="./groundUnattended.css"></style>
<style scoped>
.statistics-note { color: var(--el-text-color-secondary); font-size: 12px; }
.statistics-note { margin: 2px 0 8px; }
.syslog-category-table{display:flex;flex-direction:column;gap:4px;margin-bottom:10px}.syslog-category-table>header{display:flex;align-items:center;justify-content:space-between;padding:4px 2px;color:var(--el-text-color-secondary)}.syslog-category-table h3{margin:0;font-size:13px;color:var(--el-text-color-primary)}
.syslog-common-filters :deep(.v2-query-toolbar__fields){display:grid;grid-template-columns:repeat(6,minmax(0,1fr));align-items:center;gap:8px}.syslog-common-filters :deep(.el-date-editor){grid-column:span 2}.syslog-common-filters :deep(.el-button){min-width:0}.syslog-advanced-filters{padding:8px 0;border-top:1px solid var(--el-border-color-lighter)}.syslog-bulk-actions{display:flex;align-items:center;flex-wrap:wrap;gap:6px}.syslog-bulk-actions :deep(.el-button+.el-button){margin-left:0}.syslog-stream-row{display:grid;grid-template-columns:165px 84px minmax(120px,1fr) minmax(150px,1fr) minmax(0,2fr);align-items:center;gap:10px;width:100%;padding:0 12px;font-size:12px}.syslog-stream-row time,.syslog-stream-row small{color:var(--el-text-color-secondary)}.syslog-stream-row small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.syslog-stream-row strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media (max-width: 1350px) { .syslog-common-filters :deep(.v2-query-toolbar__fields){grid-template-columns:repeat(4,minmax(0,1fr))} }
@media (max-width: 800px) { .syslog-common-filters :deep(.v2-query-toolbar__fields){grid-template-columns:repeat(2,minmax(0,1fr))}.syslog-stream-row{grid-template-columns:1fr 72px 1fr}.syslog-stream-row span,.syslog-stream-row small{grid-column:1/-1} }
</style>
