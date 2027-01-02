<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import NcDataTable from '../table/NcDataTable.vue'
import type { NcTableColumn } from '../table/NcTableColumn'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { downloadBackendResource, getPlatformAdapter } from '../../platform/runtime'
import { unassociatedSyslogDownloadRequest } from '../../api/v2WmeshEventExport'
import { historyPageClipboard } from './nativeHistoryPageClipboard'
import { enrolledUnassociatedSyslogRawDownloadRequest, getCopyUnassociatedSyslogHistory, getEnrolledUnassociatedSyslogHistory, type CopySyslogCursor, type UnassociatedSyslogFact,
  type UnassociatedSyslogPage, type UnassociatedSyslogSelection, type UnassociatedSyslogState } from '../../api/v2CopySyslogHistory'

const props = defineProps<{ scope: {siteId: string; launchId: string}; range: Date[] | null; enrolled?: boolean }>()
const sourceIp = ref('')
const mappingState = ref<UnassociatedSyslogState>('UNMAPPED')
const page = ref<UnassociatedSyslogPage>()
const cursors = ref<(CopySyslogCursor | undefined)[]>([undefined])
const pageNumber = ref(0)
const loading = ref(false)
const error = ref('')
const copying = ref(false)
const copyNotice = ref('')
const exporting = ref(false)
const exportNotice = ref('')
const savingRaw = ref('')
const rawNotice = ref('')
let visible=true
let pending: AbortController | undefined
const selection = computed<UnassociatedSyslogSelection | undefined>(() => {
  const [start,end] = props.range ?? []
  const source = sourceIp.value.trim()
  if (!/^[0-9a-f:.]{1,45}$/.test(source) || !['UNMAPPED','AMBIGUOUS'].includes(mappingState.value)
      || !(start instanceof Date) || !(end instanceof Date) || !Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime())
      || end <= start || end.getTime() - start.getTime() > 31 * 86_400_000) return undefined
  return {...props.scope,sourceIp:source,mappingState:mappingState.value,from:start.toISOString(),before:end.toISOString()}
})
function clear() {
  pending?.abort(); pending = undefined; page.value = undefined; cursors.value = [undefined]; pageNumber.value = 0
  loading.value = false; error.value = ''; copyNotice.value = ''; exportNotice.value=''; rawNotice.value = ''
}
watch(selection,clear,{flush:'sync'})
watch(() => props.enrolled,clear,{flush:'sync'})
onBeforeUnmount(()=>{visible=false;clear()})
async function readPage(index: number, after?: CopySyslogCursor) {
  const requested = selection.value
  if (!requested || loading.value) return
  const owner = pending = new AbortController()
  loading.value = true; error.value = ''; copyNotice.value = ''; rawNotice.value = ''
  try {
    const reader = props.enrolled ? getEnrolledUnassociatedSyslogHistory : getCopyUnassociatedSyslogHistory
    const result = await reader(requested,{after,limit:32,signal:owner.signal})
    if (owner.signal.aborted || pending !== owner || selection.value !== requested) return
    page.value = result; pageNumber.value = index; cursors.value[index] = after; cursors.value.splice(index+1)
  } catch {
    if (pending === owner && !owner.signal.aborted) {
      error.value = page.value ? '未关联日志页读取失败，已保留当前页，可重试。'
        : '未关联日志读取失败。请核实实际来源 IP、保存状态和时间范围。'
    }
  }
  finally { if (pending === owner) {loading.value = false; pending = undefined} }
}
function query() { clear(); void readPage(0) }
function stopRead() {
  const owner = pending
  pending = undefined
  owner?.abort()
  loading.value = false
  error.value = page.value ? '已停止读取，当前已核验页保持不变。' : '已停止查询。'
}
function format(value: string) {
  const ns = BigInt(value), date = new Date(Number(ns/1_000_000n))
  return `${formatBusinessDateTime(date.toISOString())}.${String(date.getUTCMilliseconds()).padStart(3,'0')}${String(ns%1_000_000n).padStart(6,'0')}`
}
function originLabel(origin: UnassociatedSyslogFact['origin'], verified = false) {
  switch (origin) {
    case 'MACHINE_RETURN': return verified ? '其他电脑回传已核对' : '其他电脑回传'
    case 'NATIVE_CAPTURE': return verified ? '本机原生已核对' : '本机原生采集'
    default: return '已保存事实'
  }
}
function reportedDeviceTime(row: UnassociatedSyslogFact) {
  if (row.reported_time_text) {
    return row.device_time_with_offset ? row.reported_time_text : `${row.reported_time_text}（仅报文原文）`
  }
  return row.device_time_with_offset ?? '未记录'
}
async function copyCurrentPage() {
  const requested = selection.value, currentPage = page.value
  if (!requested || !currentPage?.items.length || loading.value || copying.value) return
  let text: string
  try {
    text = historyPageClipboard(
      ['证据', '接收时间 (UTC+8)', '实际来源 IP', '来源端口', '协议', '保存关联状态', '设备自报时间', '解析状态', '消息'],
      currentPage.items.map(row => [
        currentPage.evidence === 'MANIFEST_BOUND_COMMITTED_FACTS' || !props.enrolled
          ? '整站副本已提交未关联事实' : originLabel(row.origin, true), format(row.received_ns), row.source_ip, row.source_port, row.transport,
        row.mapping_state === 'UNMAPPED' ? '未关联' : '多重匹配未关联',
        reportedDeviceTime(row), row.parse_state === 'PARSED' ? '已解析' : '未解释',
        row.message ?? '未解析消息',
      ]),
    )
  } catch {
    copyNotice.value = '当前页无法完整复制，未改变剪贴板。'; return
  }
  copying.value = true; copyNotice.value = ''
  const isCurrent = () => selection.value === requested && page.value === currentPage
  try {
    const result = await getPlatformAdapter().writeClipboardText(text)
    if (isCurrent()) copyNotice.value = result.success ? '已复制当前页（仅当前可见结果，控制字符已转义）' : '复制当前页失败。'
  } catch {
    if (isCurrent()) copyNotice.value = '复制当前页失败。'
  } finally { copying.value = false }
}
async function exportSelectedSource() {
  const requested=selection.value
  if(!props.enrolled||!requested||exporting.value||loading.value)return
  exporting.value=true;exportNotice.value=''
  const current=()=>visible&&props.enrolled&&selection.value===requested
  try {
    const result=await downloadBackendResource(unassociatedSyslogDownloadRequest(requested))
    if(current())exportNotice.value=result.status==='saved'?'所选来源原始日志及事实对账文件已保存。'
      :result.status==='cancelled'?'已取消导出。':result.status==='started'?'已发起文件保存，尚未确认完成。':result.error||'导出未完成。'
  }catch{if(current())exportNotice.value='导出失败，请确认采集已停止并缩小时间范围后重试。'}
  finally{exporting.value=false}
}
async function saveRaw(row: UnassociatedSyslogFact) {
  const requested = selection.value, currentPage = page.value
  if (!props.enrolled || !requested || loading.value || savingRaw.value || !row.raw_evidence
      || currentPage?.evidence !== 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' || !currentPage.items.includes(row)) return
  const current = () => visible && props.enrolled && selection.value === requested && page.value === currentPage && !loading.value
  const failure = '原始报文保存失败，请确认采集已停止并核对所选记录。'
  savingRaw.value = rowKey(row)
  rawNotice.value = ''
  try {
    const result = await downloadBackendResource(enrolledUnassociatedSyslogRawDownloadRequest(requested, row, { after: cursors.value[pageNumber.value] }))
    if (current()) rawNotice.value = result.status === 'saved' ? '已核验并保存所选原始报文。'
      : result.status === 'cancelled' ? '已取消保存原始报文。'
      : result.status === 'started' ? '已发起保存，尚未确认完成。' : failure
  } catch {
    if (current()) rawNotice.value = failure
  } finally {
    savingRaw.value = ''
  }
}
const columns: NcTableColumn<UnassociatedSyslogFact>[] = [
  {key:'received_ns',label:'接收时间 (UTC+8)',valueType:'datetime',displayValue:row=>format(row.received_ns)},
  {key:'source_ip',label:'实际来源 IP',valueType:'ip'},
  {key:'source_port',label:'来源端口'},
  {key:'transport',label:'协议'},
  {key:'origin',label:'记录来源',displayValue:row=>originLabel(row.origin)},
  {key:'mapping_state',label:'保存关联状态',displayValue:row=>row.mapping_state === 'UNMAPPED' ? '未关联' : '多重匹配未关联'},
  {key:'device_time_with_offset',label:'设备自报时间',showOverflowTooltip:true,displayValue:reportedDeviceTime},
  {key:'parse_state',label:'解析状态',displayValue:row=>row.parse_state === 'PARSED' ? '已解析' : '未解释'},
  {key:'message',label:'消息',valueType:'description',showOverflowTooltip:true,displayValue:row=>row.message ?? '未解析消息'},
]
const enrolledColumns: NcTableColumn<UnassociatedSyslogFact>[] = [
  ...columns, {key:'actions',label:'操作',valueType:'actions',cellKind:'actions',actionLabels:['保存原始报文']},
]
const rowKey = (row:UnassociatedSyslogFact) => `${row.received_ns}:${row.session_id}:${row.raw_stream_id}:${row.sequence}`
</script>

<template>
  <section aria-label="整站副本未关联 Syslog" class="copy-unassociated">
    <p v-if="enrolled">按实际来源 IP 和保存状态核验记录，不补配设备或地址 ID。</p>
    <p v-else>只读已核验整站副本中的已提交日志，按实际来源 IP 和原保存关联状态查询；不补配设备或地址 ID，不推断角色，不重新核验源站 Raw。</p>
    <div class="copy-controls">
      <el-input v-model="sourceIp" aria-label="实际来源 IP" maxlength="45" placeholder="实际来源 IP（精确匹配）" />
      <el-select v-model="mappingState" aria-label="保存关联状态"><el-option label="未关联" value="UNMAPPED" /><el-option label="多重匹配未关联" value="AMBIGUOUS" /></el-select>
      <el-button type="primary" :disabled="!selection || loading" :loading="loading" @click="query">查询未关联日志</el-button>
      <el-button v-if="loading" @click="stopRead">停止查询</el-button>
      <el-button v-if="enrolled" :disabled="!selection || loading || exporting" :loading="exporting" data-testid="export-unassociated-syslog-source" @click="exportSelectedSource">导出所选来源 Raw/Facts</el-button>
    </div>
    <p v-if="enrolled">先停止采集再导出。严格按所选来源 IP、保存关联状态和时间范围逐条核对原始消息及事实，不推断设备或角色，不包含整封段其他日志；最多 4096 条或 32 MiB，超限不保存部分文件。</p>
    <p v-if="exportNotice" role="status">{{ exportNotice }}</p>
    <p v-if="rawNotice" role="status">{{ rawNotice }}</p>
    <el-alert v-if="error" :title="error" type="warning" :closable="false" />
    <template v-if="page">
      <NcDataTable table-id="ground-native-copy-unassociated-syslog" route-key="rail.ground-history-playback" :data="page.items" :columns="enrolled ? enrolledColumns : columns" :row-key="rowKey" max-height="360" empty-text="该明确来源和保存状态在所选范围内无已提交事实" auto-height>
        <template #cell-actions="{ row }">
          <el-button v-if="enrolled && row.raw_evidence && row.origin" link type="primary" :disabled="loading || !!savingRaw"
            :loading="savingRaw === rowKey(row)" data-testid="save-unassociated-syslog-raw" @click.stop="saveRaw(row)">保存原始报文</el-button>
        </template>
      </NcDataTable>
      <div class="copy-controls"><el-button :disabled="loading || copying || !page.items.length" @click="copyCurrentPage">复制当前页</el-button><span v-if="copyNotice" role="status">{{ copyNotice }}</span><el-button :disabled="loading || pageNumber === 0" @click="readPage(pageNumber-1,cursors[pageNumber-1])">未关联上一页</el-button><span>第 {{pageNumber+1}} 页</span><el-button :disabled="loading || !page.has_more || page.next_cursor === null" @click="readPage(pageNumber+1,page.next_cursor ?? undefined)">未关联下一页</el-button></div>
    </template>
  </section>
</template>
<style scoped>
.copy-unassociated{display:flex;flex-direction:column;gap:10px;border:1px solid var(--el-border-color-light);border-radius:8px;padding:12px;min-width:0}.copy-unassociated p{margin:0;color:var(--el-text-color-secondary);font-size:13px}.copy-controls{display:flex;align-items:center;flex-wrap:wrap;gap:10px}.copy-controls :deep(.el-input),.copy-controls :deep(.el-select){width:220px}
</style>
