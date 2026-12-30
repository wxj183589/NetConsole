<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import NcDataTable from '../table/NcDataTable.vue'
import type { NcTableColumn } from '../table/NcTableColumn'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { t } from '../../i18n/runtime'
import { downloadBackendResource, getPlatformAdapter, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { apiRequest } from '../../api/client'
import { getIntegerCatalogDevice, getIntegerRuntimeReady, listIntegerCatalogDevices, getIntegerQuickPingHistory,
  integerQuickPingIdText, validIntegerId, quickPingHistoryTarget, type IntegerCatalogDeviceDetail, type IntegerQuickPingFact, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { getIntegerHistoryIndex, getIntegerHistoryIndexScope, getCopyHeartbeatFact, getEnrolledHeartbeatFact, getEnrolledHeartbeatRawEvidence, historyScopeMatches as scopeMatches, exactHistoryReceiptTime, historyReceiptUtc, type CopyHeartbeatFact, type HistoryCursor, type HistoryIndexItem, type HistoryIndexPage, type HistoryKind, type HistoryRole, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { getIntegerHeartbeatFacts, integerHeartbeatIdText, type IntegerHeartbeatFact } from '../../api/v2IntegerHeartbeat'
import { enrolledSyslogRawDownloadRequest, getCopySyslogHistory, getEnrolledSyslogHistory, readEnrolledSyslogRaw, type SyslogReplaySelection, type CopySyslogPage, type CopySyslogCursor, type MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import { getLiveSyslogReplay, type LiveSyslogReplayPage } from '../../api/v2LiveSyslogReplay'
import { getV2QuickPingHistoryRawEvidence, v2QuickPingHistoryRawDownloadRequest } from '../../api/v2CollectionHistory'
import { historyPageClipboard } from './nativeHistoryPageClipboard'
import QuickPingChart from './QuickPingChart.vue'
import GroundNativeCombinedHistory from './GroundNativeCombinedHistory.vue'
import GroundNativeMultiAddressHistory from './GroundNativeMultiAddressHistory.vue'
import V2SyslogRadioEventCell from '../../views/devices/V2SyslogRadioEventCell.vue'
import GroundCopyUnassociatedSyslog from './GroundCopyUnassociatedSyslog.vue'
import { completeQuickPingProbeChart, singleHeartbeatProbeChart, type HeartbeatProbeFact } from './nativeHistoryProbePoints'
import { MAX_HISTORY_REVIEW_ROWS, reviewHistoryRange, type HistoryReviewResult } from './nativeHistoryRangeReview'
import HistoryV2TimeNavigator from '../charts/HistoryV2TimeNavigator.vue'
import { historyObservationKey, syslogObservationKey, observationPageMarkers, observationMarkerDomain, observedPageWindow, aroundObservedTime, sameReplayTarget, type ReplayTimeWindow } from './nativeHistoryPageNavigation'
import { nearbyHistoryDisplay, nearbyHistorySelection, nearbySyslogSelection, nearbySyslogDelta, lossSideSyslogSelection, type SyslogContextSide } from './nativeHistoryNeighbors'
import type { VerifiedPageProbe } from './nativeHistoryPageProbeEvidence'
import { v2UnattendedHistoryDownloadRequest } from '../../api/v2UnattendedExport'
import { syslogMessageDownloadRequest } from '../../api/v2WmeshEventExport'
import { getSwitchManagementAddressHistory, type ClosedManagementAddress } from '../../api/v2DeviceInventory'
import { readHistoryLocations, readHistoryLocationDevices, readHistoryLocationAddresses, historyLocationKey, historyPlacementContains,
  type HistoryLocation, type HistoryLocationDevice, type HistoryLocationAddress, type HistoryLocationAddressRole,
  type HistoryPlacementPeriod } from '../../api/v2HistoryLocationScope'

const props = defineProps<{ syslogOnly?: boolean }>()

type Scope = { siteId: string; launchId: string }
const scope = ref<Scope>()
const devices = ref<HistoryLocationDevice[]>([])
const locationChoices=ref<HistoryLocation[]>()
const locationKey=ref('')
const locationTime = ref<Date | null>(null)
const locationAt = computed(() => locationTime.value instanceof Date && Number.isFinite(locationTime.value.getTime())
  ? locationTime.value.toISOString() : undefined)
const locationLoading=ref(false)
const locationError=ref('')
let locationRequest:AbortController|undefined
const location=computed(()=>locationChoices.value?.find(item=>historyLocationKey(item)===locationKey.value))
const deviceNext = ref<IntegerWireId | null>(null)
const deviceSearch = ref('')
const activeDeviceSearch = ref('')
const devicePage = ref(0)
const deviceCursors = ref<(IntegerWireId | undefined)[]>([undefined])
const deviceId = ref('')
const addresses = ref<IntegerCatalogDeviceDetail['addresses']['items']>([])
const addressNext = ref<IntegerWireId | null>(null)
const addressId = ref('')
const closedAddresses = ref<ClosedManagementAddress[]>()
const closedAddressNext = ref<string | null>(null)
const closedAddressLoading = ref(false)
const closedAddressError = ref(false)
let closedAddressRequest: AbortController | undefined
const kind = ref<HistoryKind | 'SYSLOG'>(props.syslogOnly ? 'SYSLOG' : 'QUICK_PING')
const collectionId = ref('')
const syslogRunId = ref('')
const syslogSessionId = ref('')
const range = ref<Date[]>([])
const replayWindow = computed<ReplayTimeWindow | undefined>(() => {
  const [start, end] = range.value || []
  if (!(start instanceof Date) || !(end instanceof Date) || !Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime())
    || end <= start || end.getTime() - start.getTime() > 31 * 86_400_000) return undefined
  return { from: start.toISOString(), before: end.toISOString() }
})
const page = ref<HistoryIndexPage>()
const syslogPage = ref<CopySyslogPage | LiveSyslogReplayPage>()
const queryScope = ref<HistorySelection | SyslogReplaySelection>()
const cursors = ref<(HistoryCursor | CopySyslogCursor | undefined)[]>([undefined])
const pageNumber = ref(0)
const focusedObservationKey = ref<string | null>(null)
const priorQueriedRange = ref<HistorySelection | SyslogReplaySelection>()
let changingDrillRange = false
const loading = ref(false)
const catalogLoading = ref(false)
const error = ref('')
const factLoading = ref(false)
const factError = ref('')
const quickPingRawSelection = ref<{ scope: Scope; reference: Parameters<typeof getV2QuickPingHistoryRawEvidence>[1] }>()
const quickPingRawPreview = ref<{ text: string; bytes: number }>()
const quickPingRawLoading = ref(false)
const quickPingRawError = ref(false)
let quickPingRawRequest: AbortController | undefined
const quickPingRawSaving = ref(false)
const quickPingRawSaveNotice = ref('')
const heartbeatRawSelection = ref<{ requested: HistorySelection; row: HistoryIndexItem; receipt: string }>()
const heartbeatRawPreview = ref<{ text: string; bytes: number }>()
const heartbeatRawLoading = ref(false)
const heartbeatRawError = ref(false)
let heartbeatRawRequest: AbortController | undefined
const syslogRawResult = shallowRef<{ status: 'failed' } | {
  status: 'loaded'; text: string; bytes: number; selection: SyslogReplaySelection; row: MappedSyslogFact; after?: CopySyslogCursor
}>()
const syslogRawLoading = ref(false)
const syslogRawSaving = ref(false)
const syslogRawSaveNotice = ref('')
let syslogRawRequest: AbortController | undefined
const copyNotice = ref('')
const copying = ref(false)
const exportNotice = ref('')
const exporting = ref(false)
const syslogSiteExportConfirmed = ref(false)
let exportGeneration = 0
type MultiTarget = {deviceId:string;addressId:string;name:string;address:string;role:HistoryRole;deviceKind:string;addressClosed?:boolean;placement?:HistoryPlacementPeriod;historyScope?:ReplayTimeWindow & {kind:HistoryKind}}
const multiTargets = ref<MultiTarget[]>([])
const multiEnabled = computed(() => enrolledHistory.value && !unassociatedMode.value && kind.value !== 'SYSLOG')
const canAddMulti = computed(() => multiEnabled.value && !catalogLoading.value && !exporting.value && !!selectedAddress.value && !!selectedDevice.value && !!replayRole.value
  && multiTargets.value.length < 16 && !multiTargets.value.some(t=>t.deviceId===deviceId.value&&t.addressId===addressId.value))
function addMultiTarget(){
  const d=selectedDevice.value,a=selectedAddress.value,role=replayRole.value
  if(!canAddMulti.value||!d||!a||!role||kind.value==='SYSLOG')return
  multiTargets.value=[...multiTargets.value,{deviceId:deviceId.value,addressId:addressId.value,name:d.name,address:a.address,role,deviceKind:d.kind,
    ...('address_closed' in a && a.address_closed === true && {addressClosed:true}), ...(locationAt.value && {placement:d}),
    ...(historyAddressScope.value && {historyScope:historyAddressScope.value})}]
}
function removeMultiTarget(index:number){multiTargets.value=multiTargets.value.filter((_,i)=>i!==index)}
const locationAddressOpen=ref(false),locationAddresses=ref<HistoryLocationAddress[]>([])
const locationAddressRole=ref<HistoryLocationAddressRole|''>('')
const locationAddressNext=ref<IntegerWireId|null>(null),locationAddressLoading=ref(false),locationAddressError=ref('')
const locationAddressPage=ref(0),locationAddressCursors=ref<(IntegerWireId|undefined)[]>([undefined])
let locationAddressRequest:AbortController|undefined
function clearLocationAddresses(close=true){
  locationAddressRequest?.abort();locationAddressRequest=undefined;locationAddresses.value=[];locationAddressNext.value=null
  locationAddressLoading.value=false;locationAddressError.value='';locationAddressPage.value=0;locationAddressCursors.value=[undefined]
  if(close){locationAddressOpen.value=false;locationAddressRole.value=''}
}
async function loadLocationAddresses(after?:IntegerWireId,index=0){
  const binding=scope.value,expected=location.value,role=locationAddressRole.value||undefined,search=activeDeviceSearch.value||undefined
  const at = locationAt.value
  if(!binding||!expected||!multiEnabled.value)return
  locationAddressRequest?.abort();const controller=locationAddressRequest=new AbortController()
  locationAddressOpen.value=true;locationAddressLoading.value=true;locationAddresses.value=[];locationAddressError.value='';locationAddressNext.value=null
  try{
    const result=await readHistoryLocationAddresses(binding,expected,{afterId:after,name:search,role,signal:controller.signal,...(at&&{at})})
    if(locationAddressRequest!==controller||!current(binding,controller)||location.value!==expected||
      (locationAddressRole.value||undefined)!==role||(activeDeviceSearch.value||undefined)!==search||locationAt.value!==at)return
    locationAddresses.value=result.items;locationAddressNext.value=result.next_cursor;locationAddressPage.value=index
    locationAddressCursors.value[index]=after;locationAddressCursors.value.splice(index+1)
  }catch{if(locationAddressRequest===controller&&current(binding,controller))locationAddressError.value='工程地址页暂不可读，未扩大或追加任何选择。'}
  finally{if(locationAddressRequest===controller)locationAddressLoading.value=false}
}
function hasLocationAddress(row:HistoryLocationAddress){
  return multiTargets.value.some(t=>t.addressId===String(row.address_id)&&t.deviceId===String(row.device_id))
}
function toggleLocationAddress(row:HistoryLocationAddress){
  if(locationAddressLoading.value||exporting.value||!location.value||!locationAddresses.value.includes(row)||!multiEnabled.value)return
  const index=multiTargets.value.findIndex(t=>t.addressId===String(row.address_id)&&t.deviceId===String(row.device_id))
  if(index>=0){removeMultiTarget(index);return}
  if(multiTargets.value.length>=16)return
  multiTargets.value=[...multiTargets.value,{deviceId:String(row.device_id),addressId:String(row.address_id),name:row.name,address:row.address,role:row.role,deviceKind:row.kind,addressClosed:row.address_closed,
    ...(locationAt.value && {placement:row})}]
}

const multiExportSelection = computed(() => {
  const binding=scope.value,[start,end]=range.value||[]
  if(!binding||!multiEnabled.value||collectionId.value||!multiTargets.value.length||!(start instanceof Date)||!(end instanceof Date)
    ||!Number.isFinite(start.getTime())||!Number.isFinite(end.getTime())||end<=start||end.getTime()-start.getTime()>31*86_400_000
    ||kind.value==='SYSLOG')return undefined
  if (locationAt.value && multiTargets.value.some(target => !historyPlacementContains(target.placement, start, end))) return undefined
  if (multiTargets.value.some(({historyScope}) => historyScope && (historyScope.kind !== kind.value
    || historyScope.from !== replayWindow.value?.from || historyScope.before !== replayWindow.value?.before))) return undefined
  return {...binding,operation:kind.value,from:start.toISOString(),before:end.toISOString(),
    targets:multiTargets.value.map(({deviceId,addressId,role})=>({deviceId,addressId,role}))}
})
const multiQueryOpen=ref(false),singleReplayOpen=ref(false)
const multiOtherProbe=ref(false),multiSyslog=ref(false),multiMeshLocal=ref(false),multiMeshPeer=ref(false)
const meshEligibleCount=computed(()=>multiTargets.value.filter(t=>t.deviceKind==='mr'||t.deviceKind==='ac').length)
const meshBudgetExceeded=computed(()=>meshEligibleCount.value*(Number(multiMeshLocal.value)+Number(multiMeshPeer.value))>8)
const multiQueryTargets=computed(() => {
  const requested=multiExportSelection.value
  if(!requested)return []
  const kinds:('QUICK_PING'|'HEARTBEAT'|'SYSLOG')[]=[requested.operation]
  if(multiOtherProbe.value)kinds.push(requested.operation==='QUICK_PING'?'HEARTBEAT':'QUICK_PING')
  if(multiSyslog.value)kinds.push('SYSLOG')
  type BaseTarget=Omit<MultiTarget,'deviceKind'> & Scope & {from:string;before:string}
  type AxisTarget=(BaseTarget & {kind:'QUICK_PING'|'HEARTBEAT'})|(BaseTarget & {kind:'SYSLOG'})|(BaseTarget & {kind:'MR_MESH_LINK'|'AC_MESH_LINK';peer:boolean})
  if(meshBudgetExceeded.value)return []
  return multiTargets.value.flatMap(({deviceKind,placement: _placement,historyScope: _historyScope,...t})=>{
    const common={...t,siteId:requested.siteId,launchId:requested.launchId,from:requested.from,before:requested.before}
    const probes:AxisTarget[]=kinds.map(kind=>({...common,kind} as AxisTarget))
    if(deviceKind==='mr'||deviceKind==='ac'){
      const kind=deviceKind==='mr'?'MR_MESH_LINK':'AC_MESH_LINK'
      if(multiMeshLocal.value)probes.push({...common,kind,peer:false})
      if(multiMeshPeer.value)probes.push({...common,kind,peer:true})
    }
    return probes
  })
})
function queryMulti(){if(!multiQueryTargets.value.length)return;clearHistory();multiQueryOpen.value=true}
async function exportMultiHistory(combinedProbes=false){
  const requested=multiExportSelection.value
  if(!requested||!visible||exporting.value||catalogLoading.value)return
  const generation=exportGeneration
  const stillCurrent=()=>visible&&exportGeneration===generation&&multiExportSelection.value===requested
    && trustedScope()?.siteId===requested.siteId&&trustedScope()?.launchId===requested.launchId
  if(!stillCurrent())return
  exporting.value=true;exportNotice.value=''
  try{
    const result=await downloadBackendResource(v2UnattendedHistoryDownloadRequest(combinedProbes?{...requested,operation:'PROBE_COMBINED'}:requested))
    if(stillCurrent())exportNotice.value=result.status==='saved'?(combinedProbes?'Quick Ping + Heartbeat 联合 Raw/Facts 对账文件已保存。':'多地址 V2 Raw/Facts 对账文件已保存。'):
      result.status==='cancelled'?'已取消多地址导出。':result.status==='started'?'已发起保存，尚未确认完成。':result.error||'多地址导出未完成。'
  }catch{if(stillCurrent())exportNotice.value='多地址导出失败，可重试。' }
  finally{exporting.value=false}
}
const rangeReview = ref<HistoryReviewResult>()
const rangeReviewKind = ref<HistoryKind | 'SYSLOG'>()
const reviewing = computed(() => rangeReview.value?.status === 'RUNNING')
let reviewRequest: AbortController | undefined
const neighborAnchor = ref<HistoryIndexItem>()
const neighborScope = ref<HistorySelection>()
const neighborPage = ref<HistoryIndexPage>()
const neighborLoading = ref(false)
const neighborError = ref('')
const neighborRetry = ref<{ index: number; after?: HistoryCursor }>()
const neighborCursors = ref<(HistoryCursor | undefined)[]>([undefined])
const neighborPageNumber = ref(0)
let neighborRequest: AbortController | undefined
const nearbyLogAnchor = ref<Pick<HistoryIndexItem, 'received_at' | 'received_utc'>>()
const nearbyLogSide = ref<SyslogContextSide>()
const nearbyLogScope = ref<SyslogReplaySelection>()
const nearbyLogPage = ref<CopySyslogPage | LiveSyslogReplayPage>()
const nearbyLogLoading = ref(false)
const nearbyLogError = ref('')
const nearbyLogRetry = ref<{ index: number; after?: CopySyslogCursor }>()
const nearbyLogCursors = ref<(CopySyslogCursor | undefined)[]>([undefined])
const nearbyLogPageNumber = ref(0)
let nearbyLogRequest: AbortController | undefined


const combined = ref(false)
const detailScope = ref<HistorySelection>()
const pageRetry = ref<{ index: number; after?: HistoryCursor | CopySyslogCursor }>()
const facts = ref<IntegerQuickPingFact[]>([])
const historicalAddress = ref<string | null>(null)
const factEvidence = ref<'independent' | 'copy' | 'enrolled' | 'machine-return'>('independent')
const stoppedCopy = ref(false)
const enrolledHistory = ref(false)
const pagedSyslog = computed(() => stoppedCopy.value || enrolledHistory.value)
const syslogRawAvailable = computed(() => enrolledHistory.value && !stoppedCopy.value
  && syslogPage.value?.evidence === 'ENROLLED_TASKS_RAW_FACTS_RECONCILED')
const unassociatedMode = ref(false)
const syslogProtocol = ref<''|'TCP'|'UDP'>('')
const syslogKeyword = ref('')
const syslogFilterAvailable = computed(()=>props.syslogOnly && enrolledHistory.value && !unassociatedMode.value)
const syslogFilterActive = computed(()=>syslogFilterAvailable.value && !!(syslogProtocol.value||syslogKeyword.value))
const syslogIdentityFilterActive = computed(() => kind.value === 'SYSLOG' && pagedSyslog.value
  && !!(syslogRunId.value || syslogSessionId.value))
const syslogIdentityFilterInvalid = computed(() => syslogIdentityFilterActive.value
  && ![syslogRunId.value, syslogSessionId.value].every(value => !value || validIntegerId(value)))
type HeartbeatReplayFact = HeartbeatProbeFact & { evidence: 'independent' | 'copy' | 'enrolled' | 'machine-return' }
const heartbeatFact = ref<HeartbeatReplayFact>()
let catalogRequest: AbortController | undefined
let historyRequest: AbortController | undefined
let factRequest: AbortController | undefined
let removeListener: (() => void) | undefined
let visible = false
let prefilling = false
const approvedPrefilled = ref(false)
const approvedReplay = shallowRef<HistorySelection>()
const selectedDevice = computed(() => devices.value.find(item => String(item.device_id) === deviceId.value))
const canUseClosedAddresses = computed(() => enrolledHistory.value && !unassociatedMode.value
  && kind.value === 'SYSLOG' && selectedDevice.value?.kind === 'mr')
const catalogAddresses = computed(() => [
  ...addresses.value, ...(canUseClosedAddresses.value ? closedAddresses.value ?? [] : []),
])
type HistoryAddressScope = Pick<HistorySelection, 'siteId' | 'launchId' | 'kind' | 'deviceId' | 'from' | 'before'>
type HistoryAddressCursor = { address_id: IntegerWireId; role: HistoryRole }
type HistoryAddress = HistoryAddressCursor & { address: string; address_closed: boolean }
type HistoryAddressPage = {
  site_id: IntegerWireId; launch_id: string; kind: HistoryKind; device_id: IntegerWireId; received_from: string; received_before: string
  evidence: 'COMMITTED_FACT_IDENTITIES_ONLY'; coverage: 'PERSISTED_FACTS_WITHOUT_RAW_ENUMERATION'
  items: HistoryAddress[]; has_more: boolean; next_cursor: HistoryAddressCursor | null
}
const historyAddressRequest = shallowRef<AbortController>()
let historyAddressRead: Promise<void> | undefined
const historyAddresses = shallowRef<Map<string, HistoryAddress[]>>()
const historyAddressFailed = ref(false)
const approvedRole = computed(() => {
  const approved = approvedReplay.value, window = replayWindow.value
  if (approved && window && approved.deviceId === deviceId.value && approved.addressId === addressId.value && approved.kind === kind.value
    && window.from >= approved.from && window.before <= approved.before) return approved.role
})
const directHistoryAddresses = computed(() => enrolledHistory.value && !locationKey.value && !locationAt.value
  && kind.value !== 'SYSLOG' && !unassociatedMode.value)
const historyAddressScope = computed<HistoryAddressScope | undefined>(() => {
  const binding = scope.value, window = replayWindow.value
  if (directHistoryAddresses.value && !approvedRole.value && binding && window && selectedDevice.value && kind.value !== 'SYSLOG') {
    return { ...binding, ...window, kind: kind.value, deviceId: deviceId.value }
  }
})
const selectedCatalogAddress = computed(() => catalogAddresses.value.find(item => String(item.address_id) === addressId.value))
const selectedHistoricalAddresses = computed(() => historyAddresses.value?.get(addressId.value) ?? [])
const selectableAddresses = computed(() => {
  const catalog = catalogAddresses.value
  const known = new Set(catalog.map(row => String(row.address_id)))
  const discovered = Array.from(historyAddresses.value?.values() ?? [], rows => rows[0]!)
  return [...catalog, ...discovered.filter(row => !known.has(String(row.address_id)))]
})
const selectedAddress = computed(() => selectableAddresses.value.find(item => String(item.address_id) === addressId.value))
const replayRole = computed(() => {
  if (approvedRole.value) return approvedRole.value
  if (directHistoryAddresses.value) {
    const rows = selectedHistoricalAddresses.value, catalog = selectedCatalogAddress.value
    return rows.length === 1 && (!catalog || catalog.address === rows[0]!.address) ? rows[0]!.role : undefined
  }
  const role = selectedAddress.value?.role
  return role === 'PRIMARY' || role === 'BACKUP' ? role : undefined
})
const siteName = computed(() => activeSiteContext.value?.displayName || '当前局点')
const addressLabel = (role: string) => role === 'PRIMARY' ? '主管理地址' : '备用管理地址'
const probeChart = computed(() => {
  const requested = detailScope.value ?? queryScope.value
  if (!requested || requested.kind === 'SYSLOG') return undefined
  if (requested.kind === 'HEARTBEAT') return heartbeatFact.value ? singleHeartbeatProbeChart(heartbeatFact.value, addressLabel(requested.role)) : undefined
  return completeQuickPingProbeChart(facts.value, addressLabel(requested.role), historicalAddress.value)
})
const pageMarkers = computed(() => queryScope.value
  ? observationPageMarkers(queryScope.value.kind, page.value?.items ?? [], syslogPage.value?.items ?? []) : [])
const markerDomain = computed(() => observationMarkerDomain(pageMarkers.value))
const pageTimeWindow = computed(() => queryScope.value ? observedPageWindow(queryScope.value, pageMarkers.value) : undefined)
const focus30sWindow = computed(() => queryScope.value && focusedTime.value ? aroundObservedTime(queryScope.value,focusedTime.value,30_000) : undefined)
const focus5mWindow = computed(() => queryScope.value && focusedTime.value ? aroundObservedTime(queryScope.value,focusedTime.value,300_000) : undefined)

const focusedTime = computed(() => pageMarkers.value.find(event => event.event_id === focusedObservationKey.value)?.timestamp ?? null)
const visibleHistoryItems = computed(() => focusedObservationKey.value ?
  (page.value?.items ?? []).filter(row => rowKey(row) === focusedObservationKey.value) : page.value?.items ?? [])
const visibleSyslogItems = computed(() => focusedObservationKey.value ?
  (syslogPage.value?.items ?? []).filter(row => syslogRowKey(row) === focusedObservationKey.value) : syslogPage.value?.items ?? [])
function focusObservation(key: string) {
  if (focusedObservationKey.value !== key && pageMarkers.value.some(event => event.event_id === key)) {
    clearFacts(); clearNearbyLogs(); clearNeighbors()
    focusedObservationKey.value = key; copyNotice.value = ''
  }
}
function clearObservationFocus() {
  if (focusedObservationKey.value !== null) { clearFacts(); clearNearbyLogs(); clearNeighbors() }
  focusedObservationKey.value = null; copyNotice.value = ''
}
const format = (value: string) => `${formatBusinessDateTime(value)}.${String(new Date(value).getUTCMilliseconds()).padStart(3, '0')}`
const selection = computed<HistorySelection | SyslogReplaySelection | undefined>(() => {
  const current = scope.value, role = replayRole.value, window = replayWindow.value
  if (!current || !window || !deviceId.value || !selectedAddress.value || !role) return undefined
  if (locationAt.value && (!location.value || !historyPlacementContains(selectedDevice.value, new Date(window.from), new Date(window.before)))) return undefined
  const base = { ...current, ...window, deviceId: deviceId.value, addressId: addressId.value }
  if (kind.value === 'SYSLOG') {
    if (syslogIdentityFilterInvalid.value) return undefined
    const identity = syslogIdentityFilterActive.value ? {
      ...(syslogRunId.value && { runId: syslogRunId.value }),
      ...(syslogSessionId.value && { sessionId: syslogSessionId.value }),
    } : {}
    if (syslogFilterAvailable.value) {
      if (!['','TCP','UDP'].includes(syslogProtocol.value)||syslogKeyword.value.length>128||/[\x00-\x1f\x7f]/.test(syslogKeyword.value)) return undefined
      return {...base,kind:'SYSLOG',...identity,...(syslogProtocol.value?{transport:syslogProtocol.value}:{}),...(syslogKeyword.value?{keyword:syslogKeyword.value}:{})}
    }
    return {...base,kind:'SYSLOG',...identity}
  }
  return { ...base, kind: kind.value, role, ...(collectionId.value ? { collectionId: collectionId.value } : {}) }
})
const combinedTarget = computed(() => {
  const requested = selection.value, role = replayRole.value
  if (!requested || !role || syslogFilterActive.value || syslogIdentityFilterActive.value || (requested.kind !== 'SYSLOG' && requested.collectionId)) return undefined
  const {kind: _kind, ...target} = requested
  return {...target, role}
})
function openCombined() { if (!combinedTarget.value || !pagedSyslog.value) return; clearHistory(); combined.value = true }
const singleReplayTargets=computed(()=>{
  const requested=selection.value,device=selectedDevice.value,address=selectedAddress.value,role=replayRole.value
  if(!enrolledHistory.value||!requested||!device||!address||!role||unassociatedMode.value||syslogFilterActive.value||syslogIdentityFilterActive.value)return []
  const target={...requested,name:device.name,address:address.address,role}
  return [target]
})
function openSingleReplay(){clearHistory();if(singleReplayTargets.value.length)singleReplayOpen.value=true}
const exportSelection = computed(() => {
  const requested = selection.value
  if (!requested || (requested.kind === 'QUICK_PING' && !enrolledHistory.value) || unassociatedMode.value || syslogFilterActive.value || syslogIdentityFilterActive.value) return undefined
  if (requested.kind === 'SYSLOG' && locationAt.value) return undefined
  return requested.kind === 'SYSLOG'
    ? { ...requested, operation: 'SYSLOG' as const, deviceId: undefined, addressId: undefined }
    : { ...requested, role: enrolledHistory.value || stoppedCopy.value ? requested.role : undefined, operation: requested.kind }
})
const selectedSyslogExport = computed(() => {
  const requested=selection.value
  const address=selectedAddress.value
  if(!enrolledHistory.value || !requested || requested.kind!=='SYSLOG' || unassociatedMode.value || syslogFilterActive.value || syslogIdentityFilterActive.value
    || !address || (address.role!=='PRIMARY' && address.role!=='BACKUP')) return undefined
  return {...requested,role:address.role as 'PRIMARY'|'BACKUP'}
})
function trustedScope() {
  const runtime = getRuntimeConfig(), site = activeSiteContext.value
  const current = runtime.integerPersistentReadOnly
  return runtime.hostType === 'electron' && current && siteContextState.value === 'ready'
    && site?.siteId === current.siteId && site.revision === current.launchId ? current : undefined
}
function current(expected: Scope, controller: AbortController) {
  const binding = trustedScope()
  return visible && !controller.signal.aborted && !!binding && binding.siteId === expected.siteId && binding.launchId === expected.launchId
}
async function readHistoryAddresses(expected: HistoryAddressScope, signal: AbortSignal) {
  const limit = 100
  const params = new URLSearchParams({ site_id: expected.siteId, requested_launch_id: expected.launchId, kind: expected.kind,
    device_id: expected.deviceId, received_from: expected.from, received_before: expected.before, limit: String(limit) })
  const rowsById = new Map<string, HistoryAddress[]>()
  let previous: HistoryAddressCursor | undefined
  // Read all pages before authorizing any address. Its second role can be on the next page.
  for (;;) {
    signal.throwIfAborted()
    const page = await apiRequest<HistoryAddressPage>('/api/v2/integer/history-index/device-addresses?' + params, { signal, coalesce: false })
    signal.throwIfAborted()
    if (!page || !scopeMatches(page, expected) || page.kind !== expected.kind || integerQuickPingIdText(page.device_id) !== expected.deviceId
      || page.received_from !== expected.from || page.received_before !== expected.before
      || page.evidence !== 'COMMITTED_FACT_IDENTITIES_ONLY' || page.coverage !== 'PERSISTED_FACTS_WITHOUT_RAW_ENUMERATION'
      || !Array.isArray(page.items) || page.items.length > limit || typeof page.has_more !== 'boolean') throw new Error('历史地址范围不匹配')
    for (const row of page.items) {
      const id = integerQuickPingIdText(row?.address_id), after = BigInt(previous?.address_id ?? 0)
      if (!row || !id || BigInt(id) < after || (BigInt(id) === after && (previous?.role !== 'PRIMARY' || row.role !== 'BACKUP'))
        || (row.role !== 'PRIMARY' && row.role !== 'BACKUP') || typeof row.address_closed !== 'boolean'
        || typeof row.address !== 'string' || !/^[0-9a-f:.]{2,45}$/i.test(row.address)) throw new Error('历史地址身份无效')
      const observed = rowsById.get(id) ?? []
      observed.push(row); rowsById.set(id, observed)
      previous = row
    }
    if (!page.has_more) {
      if (page.next_cursor !== null) throw new Error('历史地址分页无效')
      return rowsById
    }
    if (page.items.length !== limit || !previous || !page.next_cursor
      || integerQuickPingIdText(page.next_cursor.address_id) !== String(previous.address_id) || page.next_cursor.role !== previous.role) {
      throw new Error('历史地址分页无效')
    }
    params.set('after_address_id', String(previous.address_id))
    params.set('after_role', previous.role)
  }
}
function loadHistoryAddresses(expected: HistoryAddressScope | undefined = historyAddressScope.value) {
  historyAddressRequest.value?.abort(); historyAddressRequest.value = undefined
  historyAddresses.value = undefined; historyAddressFailed.value = false; historyAddressRead = undefined
  if (!expected || !visible || prefilling) return
  const controller = historyAddressRequest.value = new AbortController()
  const ownsRequest = () => historyAddressRequest.value === controller && historyAddressScope.value === expected && current(expected, controller)
  historyAddressRead = readHistoryAddresses(expected, controller.signal).then(rows => {
    if (ownsRequest()) historyAddresses.value = rows
  }).catch(() => {
    if (ownsRequest()) historyAddressFailed.value = true
  }).finally(() => {
    if (historyAddressRequest.value === controller) historyAddressRequest.value = undefined
  })
}
function clearFacts() {
  quickPingRawRequest?.abort(); quickPingRawRequest = undefined
  quickPingRawSelection.value = undefined; quickPingRawPreview.value = undefined
  quickPingRawLoading.value = false; quickPingRawError.value = false
  quickPingRawSaveNotice.value = ''
  heartbeatRawRequest?.abort(); heartbeatRawRequest = undefined
  heartbeatRawSelection.value = undefined; heartbeatRawPreview.value = undefined
  heartbeatRawLoading.value = false; heartbeatRawError.value = false
  syslogRawRequest?.abort(); syslogRawRequest = undefined
  syslogRawResult.value = undefined; syslogRawLoading.value = false
  syslogRawSaveNotice.value = ''
  detailScope.value = undefined
  factRequest?.abort(); factRequest = undefined; facts.value = []; heartbeatFact.value = undefined; historicalAddress.value = null; factEvidence.value = 'independent'
  factError.value = ''; factLoading.value = false
}
function clearNearbyLogs() {
  nearbyLogRequest?.abort(); nearbyLogRequest = undefined
  nearbyLogAnchor.value = undefined; nearbyLogScope.value = undefined; nearbyLogPage.value = undefined; nearbyLogLoading.value = false; nearbyLogError.value = ''
  nearbyLogCursors.value = [undefined]; nearbyLogPageNumber.value = 0; nearbyLogRetry.value = undefined; nearbyLogSide.value = undefined
}
function clearNeighbors() {
  neighborRequest?.abort(); neighborRequest = undefined
  neighborAnchor.value = undefined; neighborScope.value = undefined; neighborPage.value = undefined; neighborLoading.value = false; neighborError.value = ''
  neighborCursors.value = [undefined]; neighborPageNumber.value = 0; neighborRetry.value = undefined
}
function clearHistory() {
  combined.value = false; multiQueryOpen.value=false; singleReplayOpen.value=false
  clearObservationFocus(); clearNearbyLogs(); clearNeighbors()
  reviewRequest?.abort(); reviewRequest = undefined; rangeReview.value = undefined; rangeReviewKind.value = undefined
  historyRequest?.abort(); historyRequest = undefined; page.value = undefined; syslogPage.value = undefined; queryScope.value = undefined; pageRetry.value = undefined
  cursors.value = [undefined]; pageNumber.value = 0; loading.value = false; error.value = ''; copyNotice.value = ''; exportNotice.value = ''
  exportGeneration += 1; syslogSiteExportConfirmed.value = false
  clearFacts()
}
function reset() {
  clearLocationAddresses();multiTargets.value=[];multiOtherProbe.value=false;multiSyslog.value=false;multiMeshLocal.value=false;multiMeshPeer.value=false
  locationRequest?.abort();locationRequest=undefined;locationChoices.value=undefined;locationKey.value='';locationLoading.value=false;locationError.value='';locationTime.value=null
  priorQueriedRange.value = undefined
  approvedReplay.value = undefined
  clearClosedAddresses()
  catalogRequest?.abort(); catalogRequest = undefined; scope.value = undefined; stoppedCopy.value = false; enrolledHistory.value = false; unassociatedMode.value = false; syslogProtocol.value='';syslogKeyword.value='';syslogRunId.value='';syslogSessionId.value=''; approvedPrefilled.value = false; range.value = []; if (props.syslogOnly) kind.value = 'SYSLOG'; else if (kind.value === 'SYSLOG') kind.value = 'QUICK_PING'; devices.value = []; deviceNext.value = null
  deviceSearch.value = ''; activeDeviceSearch.value = ''; devicePage.value = 0; deviceCursors.value = [undefined]
  deviceId.value = ''; addressId.value = ''; collectionId.value = ''; addresses.value = []; addressNext.value = null; catalogLoading.value = false; clearHistory()
}

async function loadDevices(expected: Scope, after?: IntegerWireId, index = 0) {
  catalogRequest?.abort(); const controller = catalogRequest = new AbortController()
  catalogLoading.value = true; error.value = ''; devices.value = []; deviceNext.value = null
  try {
    const selected = location.value
    const at = locationAt.value
    if (at && !selected) return
    const result = selected ? await readHistoryLocationDevices(expected,selected,{afterId:after,name:activeDeviceSearch.value||undefined,signal:controller.signal,...(at&&{at})})
      : await listIntegerCatalogDevices(expected.siteId, { afterId: after, limit: 100, signal: controller.signal, ...(activeDeviceSearch.value ? { search: { field: 'name', value: activeDeviceSearch.value } as const } : {}) })
    if(selected!==location.value||at!==locationAt.value)return
    if (catalogRequest !== controller || !current(expected, controller)) return
    if (!scopeMatches(result, expected) || !Array.isArray(result.items) || result.items.length > 100
      || typeof result.has_more !== 'boolean' || result.items.some(item => !integerQuickPingIdText(item.device_id) || typeof item.name !== 'string')
      || result.has_more && (result.items.length !== 100 || integerQuickPingIdText(result.next_cursor) !== integerQuickPingIdText(result.items.at(-1)?.device_id) || result.next_cursor === after)
      || !result.has_more && result.next_cursor !== null) throw new Error('目录范围无效')
    devices.value = result.items; deviceNext.value = result.next_cursor; devicePage.value = index
    deviceCursors.value[index] = after; deviceCursors.value.splice(index + 1)
  } catch { if (catalogRequest === controller && current(expected, controller)) error.value = '设备目录读取失败。' }
  finally { if (catalogRequest === controller) catalogLoading.value = false }
}
async function prefillApproved(binding: Scope, controller: AbortController): Promise<boolean> {
  try {
    const approved = await getIntegerHistoryIndexScope(binding, controller.signal)
    if (!approved || catalogRequest !== controller || !current(binding, controller)) return false
    const targets = await listIntegerCatalogDevices(binding.siteId, { limit: 1, search: { field: 'device_id', value: approved.deviceId }, signal: controller.signal })
    if (!scopeMatches(targets, binding) || targets.has_more !== false || targets.next_cursor !== null || targets.items.length !== 1
      || integerQuickPingIdText(targets.items[0]?.device_id) !== approved.deviceId || typeof targets.items[0]?.name !== 'string'
      || catalogRequest !== controller || !current(binding, controller)) return false
    const detail = await getIntegerCatalogDevice(binding.siteId, approved.deviceId, { signal: controller.signal })
    if (!scopeMatches(detail, binding) || integerQuickPingIdText(detail.device.device_id) !== approved.deviceId
      || !Array.isArray(detail.addresses.items) || detail.addresses.items.length > 100 || typeof detail.addresses.has_more !== 'boolean'
      || (detail.addresses.has_more ? detail.addresses.items.length !== 100 || integerQuickPingIdText(detail.addresses.next_cursor) !== integerQuickPingIdText(detail.addresses.items.at(-1)?.address_id) : detail.addresses.next_cursor !== null)
      || catalogRequest !== controller || !current(binding, controller)) return false
    const valid = detail.addresses.items.filter(item => integerQuickPingIdText(item.address_id) !== null && (item.role === 'PRIMARY' || item.role === 'BACKUP') && typeof item.address === 'string' && item.address.length > 0)
    if (valid.filter(item => integerQuickPingIdText(item.address_id) === approved.addressId).length !== 1) return false
    prefilling = true
    try {
      devices.value = targets.items; deviceId.value = approved.deviceId
      addresses.value = valid; addressNext.value = detail.addresses.next_cursor; addressId.value = approved.addressId
      kind.value = approved.kind; range.value = [new Date(approved.from), new Date(approved.before)]
      approvedReplay.value = approved
      approvedPrefilled.value = true
    } finally { prefilling = false }
    return true
  } catch { return false }
}
async function refresh() {
  reset()
  const binding = trustedScope()
  if (!visible || !binding) return
  const controller = catalogRequest = new AbortController()
  catalogLoading.value = true
  try {
    const ready = await getIntegerRuntimeReady(controller.signal)
    if (catalogRequest !== controller || !current(binding, controller)) return
    if (!scopeMatches(ready, binding) || ready.model !== 'netconsole-v2-integer' || ready.status !== 'ready' || ready.schema_version !== 1 || ready.profile !== 'persistent-readonly') throw new Error('局点不匹配')
    scope.value = binding; stoppedCopy.value = (ready as typeof ready & { stopped_copy_readonly?: unknown }).stopped_copy_readonly === true
    enrolledHistory.value = !stoppedCopy.value && (ready as typeof ready & { enrolled_history_read?: unknown }).enrolled_history_read === true
    if (props.syslogOnly && !pagedSyslog.value) {
      scope.value = undefined; error.value = '当前未确认正式 Syslog 历史读取，未回退到最近封段。'; return
    }
    if (!props.syslogOnly && !stoppedCopy.value && await prefillApproved(binding, controller)) return
    if (catalogRequest === controller && current(binding, controller)) await loadDevices(binding)
  } catch { if (catalogRequest === controller && current(binding, controller)) error.value = '当前局点历史目录尚不可用。' }
  finally { if (catalogRequest === controller) catalogLoading.value = false }
}
function exportStillCurrent(requested: NonNullable<typeof exportSelection.value>, generation: number): boolean {
  const binding = trustedScope()
  return visible && exportGeneration === generation && exportSelection.value === requested
    && binding?.siteId === requested.siteId && binding.launchId === requested.launchId
}
async function exportV2History(): Promise<void> {
  const requested = exportSelection.value
  const generation = exportGeneration
  if (!requested || exporting.value || !exportStillCurrent(requested, generation)) return
  // Syslog's existing V2 export contract is site-wide, not the selected
  // replay device/address. Never silently widen the user's replay selection.
  if (requested.operation === 'SYSLOG' && !syslogSiteExportConfirmed.value) return
  syslogSiteExportConfirmed.value = false
  exporting.value = true; exportNotice.value = ''
  try {
    const result = await downloadBackendResource(v2UnattendedHistoryDownloadRequest(requested))
    if (!exportStillCurrent(requested, generation)) return
    const label = requested.operation === 'SYSLOG' ? '整站 Syslog Raw/Facts' : 'V2 Raw/Facts'
    exportNotice.value = result.status === 'saved' ? `${label} 对账文件已保存。`
      : result.status === 'cancelled' ? '已取消 V2 导出。'
      : result.status === 'started' ? '已发起 V2 文件保存，尚未确认完成。'
      : result.error || 'V2 导出未完成。'
  } catch {
    if (exportStillCurrent(requested, generation)) exportNotice.value = 'V2 导出失败，可重试。'
  } finally { exporting.value = false }
}
async function exportSelectedSyslogMessages() {
  const requested=selectedSyslogExport.value
  const generation=exportGeneration
  const stillCurrent=()=>{
    const binding=trustedScope()
    return !!requested && visible && exportGeneration===generation && selectedSyslogExport.value===requested
      && binding?.siteId===requested.siteId && binding.launchId===requested.launchId
  }
  if(!requested || exporting.value || !stillCurrent())return
  syslogSiteExportConfirmed.value=false
  exporting.value=true;exportNotice.value=''
  try{
    const result=await downloadBackendResource(syslogMessageDownloadRequest(requested,{
      deviceId:requested.deviceId,addressId:requested.addressId,role:requested.role,startTime:requested.from,endTime:requested.before}))
    if(stillCurrent())exportNotice.value=result.status==='saved'?'所选地址原始日志及事实对账文件已保存。':
      result.status==='cancelled'?'已取消所选地址 Syslog 导出。':
      result.status==='started'?'已发起所选地址 Syslog 文件保存，尚未确认完成。':
      result.error||'所选地址 Syslog 导出未完成。'
  }catch{if(stillCurrent())exportNotice.value='所选地址 Syslog 导出失败，可重试。'}
  finally{exporting.value=false}
}
async function loadLocationChoices(){
  const expected=scope.value
  if(!expected||!enrolledHistory.value||locationLoading.value)return
  locationRequest?.abort();const controller=locationRequest=new AbortController()
  locationLoading.value=true;locationError.value=''
  try{
    const at = locationAt.value
    const result = await readHistoryLocations(expected, controller.signal, at)
    if(locationRequest!==controller||!current(expected,controller)||at!==locationAt.value)return
    locationChoices.value=result
    if(locationKey.value&&!result.some(item=>historyLocationKey(item)===locationKey.value)){
      locationError.value='原选工程登记已变化，请重新选择。';clearLocationAddresses();multiTargets.value=[];locationKey.value='';deviceId.value='';devices.value=[];clearHistory()
    }
  }catch{if(locationRequest===controller&&current(expected,controller))locationError.value='工程登记暂不可读，未自动扩大到其他位置。'}
  finally{if(locationRequest===controller)locationLoading.value=false}
}
async function changeLocationTime() {
  locationRequest?.abort()
  locationRequest = undefined
  locationLoading.value = false
  locationChoices.value = undefined
  locationKey.value = ''
  await selectLocation()
  await loadLocationChoices()
}
async function selectLocation(){
  clearLocationAddresses();multiTargets.value=[]
  const expected=scope.value
  if(!expected)return
  deviceId.value='';clearHistory();approvedPrefilled.value=false;deviceCursors.value=[undefined];devicePage.value=0
  activeDeviceSearch.value=deviceSearch.value.trim()
  if(locationKey.value&&!location.value){devices.value=[];locationError.value='未核实工程登记。';return}
  await loadDevices(expected)
}
async function searchDevices() {
  clearLocationAddresses();
  const binding = scope.value
  if (!binding) return
  deviceId.value = ''; activeDeviceSearch.value = deviceSearch.value.trim(); deviceCursors.value = [undefined]; devicePage.value = 0
  if (activeDeviceSearch.value.length > 100) { error.value = '设备名称查询过长。'; return }
  await loadDevices(binding)
}
async function browseDevices(index: number, after?: IntegerWireId) {
  const binding = scope.value
  if (!binding) return
  deviceId.value = ''; await loadDevices(binding, after, index)
}
async function loadDevice(value: string, after?: IntegerWireId) {
  catalogRequest?.abort(); if (after === undefined) { addresses.value = []; clearClosedAddresses() }
  addressNext.value = null; addressId.value = ''; clearHistory()
  const binding = scope.value
  if (!binding || !devices.value.some(item => String(item.device_id) === value)) return
  const controller = catalogRequest = new AbortController(); catalogLoading.value = true
  try {
    const detail = await getIntegerCatalogDevice(binding.siteId, value, { signal: controller.signal, afterAddressId: after })
    if (catalogRequest !== controller || !current(binding, controller) || deviceId.value !== value) return
    if (!scopeMatches(detail, binding) || integerQuickPingIdText(detail.device.device_id) !== value || !Array.isArray(detail.addresses.items) || detail.addresses.items.length > 100
      || typeof detail.addresses.has_more !== 'boolean' || detail.addresses.has_more && (detail.addresses.items.length !== 100 || integerQuickPingIdText(detail.addresses.next_cursor) !== integerQuickPingIdText(detail.addresses.items.at(-1)?.address_id) || detail.addresses.next_cursor === after)
      || !detail.addresses.has_more && detail.addresses.next_cursor !== null) throw new Error('设备范围不匹配')
    const valid = detail.addresses.items.filter(item => integerQuickPingIdText(item.address_id) !== null && (item.role === 'PRIMARY' || item.role === 'BACKUP') && typeof item.address === 'string' && item.address.length > 0)
    addresses.value = after === undefined ? valid : [...addresses.value, ...valid]; addressNext.value = detail.addresses.next_cursor
  } catch { if (catalogRequest === controller && current(binding, controller)) error.value = '设备管理地址读取失败。' }
  finally { if (catalogRequest === controller) catalogLoading.value = false }
}
function clearClosedAddresses() {
  closedAddressRequest?.abort()
  closedAddressRequest = undefined
  if (closedAddresses.value?.some(item => String(item.address_id) === addressId.value)) addressId.value = ''
  closedAddresses.value = undefined
  closedAddressNext.value = null
  closedAddressLoading.value = false
  closedAddressError.value = false
}
async function loadClosedAddresses() {
  const binding = scope.value
  const device = deviceId.value
  if (!binding || !canUseClosedAddresses.value || closedAddressLoading.value) return
  const before = closedAddressNext.value
  const request = closedAddressRequest = new AbortController()
  closedAddressLoading.value = true
  closedAddressError.value = false
  const requestIsCurrent = () => closedAddressRequest === request && current(binding, request)
    && deviceId.value === device && canUseClosedAddresses.value
  try {
    const result = await getSwitchManagementAddressHistory(binding.siteId, binding.launchId, device, before, request.signal)
    if (!requestIsCurrent()) return
    if (!scopeMatches(result, binding) || result.model !== 'netconsole-v2-integer' || result.schema_version !== 1
      || integerQuickPingIdText(result.device_id) !== device || !Array.isArray(result.items) || result.items.length > 20) {
      throw new Error('历史管理地址范围不一致')
    }
    const known = new Set([...addresses.value, ...(closedAddresses.value ?? [])].map(row => String(row.address_id)))
    let previous = before
    for (const row of result.items) {
      const id = integerQuickPingIdText(row?.address_id)
      if (!id || known.has(id) || (previous !== null && BigInt(id) >= BigInt(previous))
        || (row.role !== 'PRIMARY' && row.role !== 'BACKUP') || typeof row.address !== 'string'
        || !/^[0-9a-f:.]{2,45}$/i.test(row.address) || typeof row.closed_at_ns !== 'string' || !validIntegerId(row.closed_at_ns)
        || (row.opened_at_ns !== null && (typeof row.opened_at_ns !== 'string' || !validIntegerId(row.opened_at_ns)
          || BigInt(row.opened_at_ns) >= BigInt(row.closed_at_ns)))) {
        throw new Error('历史管理地址数据无效')
      }
      previous = id
    }
    const next = integerQuickPingIdText(result.next_cursor)
    if (result.next_cursor !== null && (!next || result.items.length !== 20 || next !== previous)) {
      throw new Error('历史管理地址分页无效')
    }
    closedAddresses.value = [...(closedAddresses.value ?? []), ...result.items]
    closedAddressNext.value = next
  } catch {
    if (requestIsCurrent()) closedAddressError.value = true
  } finally {
    if (closedAddressRequest === request) {
      closedAddressRequest = undefined
      closedAddressLoading.value = false
    }
  }
}
async function readPage(index: number, after?: HistoryCursor | CopySyslogCursor) {
  const requested = queryScope.value
  if (!requested) return
  const previous = page.value
  const attempt = { index, after }
  pageRetry.value = attempt
  historyRequest?.abort(); clearFacts(); clearObservationFocus(); clearNearbyLogs(); clearNeighbors(); page.value = undefined; syslogPage.value = undefined; error.value = ''; copyNotice.value = ''; loading.value = true
  const controller = historyRequest = new AbortController()
  try {
    if (requested.kind === 'SYSLOG') {
      if (after && (!pagedSyslog.value || !('received_ns' in after))) throw new Error('Syslog 查询范围不匹配')
      const result = pagedSyslog.value ? await (stoppedCopy.value ? getCopySyslogHistory : getEnrolledSyslogHistory)(requested, { after: after as CopySyslogCursor | undefined, signal: controller.signal })
        : await getLiveSyslogReplay(requested, controller.signal)
      if (historyRequest !== controller || !current(requested, controller)) return
      syslogPage.value = result
    } else {
      if (after && !('received_utc' in after)) throw new Error('历史查询范围不匹配')
      const result = await getIntegerHistoryIndex(requested, { after: after as HistoryCursor | undefined, signal: controller.signal })
      if (historyRequest !== controller || !current(requested, controller)) return
      page.value = result
    }
    pageRetry.value = undefined
    pageNumber.value = index
    cursors.value[index] = after
    cursors.value.splice(index + 1)
  } catch {
    if (historyRequest === controller && current(requested, controller)) {
      // A new range clears the page in query(). Only restore the same query's
      // verified index, never a pending or failed Raw preview.
      if (previous && queryScope.value === requested) page.value = previous
      error.value = page.value
        ? '翻页失败，仍显示本次查询已核证的第 ' + (pageNumber.value + 1) + ' 页。'
        : '当前历史范围未获批准或暂不可读。未改用旧历史。'
    }
  }
  finally { if (historyRequest === controller) loading.value = false }
}
function retryPage() {
  const attempt = pageRetry.value
  if (!attempt || loading.value || !queryScope.value) return
  void readPage(attempt.index, attempt.after)
}
function query() {
  const selected = selection.value
  clearHistory()
  if (!selected) return
  queryScope.value = selected; void readPage(0)
}
const canRestoreQueriedRange = computed(() => !!priorQueriedRange.value && !!selection.value && sameReplayTarget(priorQueriedRange.value,selection.value))
async function setReplayWindow(window: ReplayTimeWindow, requested: HistorySelection | SyslogReplaySelection, restore?: HistorySelection | SyslogReplaySelection) {
  changingDrillRange = true
  try { range.value = [new Date(window.from),new Date(window.before)] }
  finally { changingDrillRange = false }
  const addressRead = historyAddressRead
  if (addressRead) await addressRead
  const selected = selection.value
  if (addressRead !== historyAddressRead || !selected || selected.from !== window.from || selected.before !== window.before
    || !sameReplayTarget(requested, selected)) return
  priorQueriedRange.value = restore
  query()
}
function drillToWindow(window: ReplayTimeWindow | undefined) {
  const requested = queryScope.value, chosen = selection.value
  if (!window || !requested || !chosen || !sameReplayTarget(requested, chosen) || loading.value || !(page.value || syslogPage.value)
    || window.from < requested.from || window.before > requested.before || window.from >= window.before) return
  void setReplayWindow(window, requested, requested)
}
function restoreQueriedRange() {
  const previous = priorQueriedRange.value
  if (!previous || !canRestoreQueriedRange.value || loading.value) return
  priorQueriedRange.value = undefined
  void setReplayWindow(previous, previous)
}
async function readNearbyLogPage(index: number, after?: CopySyslogCursor) {
  const requested = nearbyLogScope.value
  if (!requested || !nearbyLogAnchor.value || (after && !pagedSyslog.value)) return
  nearbyLogRequest?.abort()
  const controller = nearbyLogRequest = new AbortController()
  nearbyLogPage.value = undefined; nearbyLogError.value = ''; nearbyLogRetry.value = undefined; nearbyLogLoading.value = true
  try {
    const result = pagedSyslog.value ? await (stoppedCopy.value ? getCopySyslogHistory : getEnrolledSyslogHistory)(requested, { after, limit: 32, signal: controller.signal })
      : await getLiveSyslogReplay(requested, controller.signal)
    if (nearbyLogRequest !== controller || !current(requested, controller)) return
    nearbyLogPage.value = result; nearbyLogPageNumber.value = index
    nearbyLogCursors.value[index] = after; nearbyLogCursors.value.splice(index + 1)
  } catch {
    if (nearbyLogRequest === controller && current(requested, controller)) {
      nearbyLogError.value = '附近 Syslog 日志没有独立读取批准或当前不可读；不能据此判断有无日志。'
      nearbyLogRetry.value = { index, after }
    }
  }
  finally { if (nearbyLogRequest === controller) nearbyLogLoading.value = false }
}
function showNearbyLogs(row: HistoryIndexItem, exactSelection?: HistorySelection) {
  const requested = exactSelection ?? queryScope.value
  if (!requested || requested.kind === 'SYSLOG') return
  clearNearbyLogs()
  try {
    nearbyLogScope.value = nearbySyslogSelection(requested, row)
    nearbyLogAnchor.value = row
    void readNearbyLogPage(0)
  } catch { nearbyLogError.value = '所选索引已不在当前历史范围内。' }
}
function showLossContext(probe: VerifiedPageProbe, side: SyslogContextSide) {
  clearNearbyLogs()
  nearbyLogSide.value = side
  nearbyLogAnchor.value = { received_at: probe.receivedAt, received_utc: probe.receivedAt }
  nearbyLogScope.value = lossSideSyslogSelection(probe.target, probe.receivedAt, side)
  if (nearbyLogScope.value) void readNearbyLogPage(0)
}
async function readNeighborPage(index: number, after?: HistoryCursor) {
  const requested = neighborScope.value
  if (!requested || !neighborAnchor.value) return
  neighborRequest?.abort()
  const controller = neighborRequest = new AbortController()
  neighborPage.value = undefined; neighborError.value = ''; neighborRetry.value = undefined; neighborLoading.value = true
  try {
    const result = await getIntegerHistoryIndex(requested, { after, limit: 32, signal: controller.signal })
    if (neighborRequest !== controller || !current(requested, controller)) return
    neighborPage.value = result; neighborPageNumber.value = index
    neighborCursors.value[index] = after; neighborCursors.value.splice(index + 1)
  } catch {
    if (neighborRequest === controller && current(requested, controller)) {
      neighborError.value = '相邻已提交索引暂不可读；未推断或补写任何采样。'
      neighborRetry.value = { index, after }
    }
  }
  finally { if (neighborRequest === controller) neighborLoading.value = false }
}
function showNeighbors(row: HistoryIndexItem) {
  const requested = queryScope.value
  if (!requested || requested.kind === 'SYSLOG') return
  clearNeighbors()
  try {
    neighborScope.value = nearbyHistorySelection(requested, row)
    neighborAnchor.value = row
    void readNeighborPage(0)
  } catch { neighborError.value = '所选索引已不在当前历史范围内。' }
}
function neighborLabel(row: HistoryIndexItem) {
  if (!neighborScope.value || !neighborAnchor.value) return ''
  const display = nearbyHistoryDisplay(neighborScope.value, neighborAnchor.value, row)
  return display.selected ? '所选记录' : `${display.deltaMs > 0 ? '+' : ''}${display.deltaMs} ms`
}
const neighborColumns: NcTableColumn<HistoryIndexItem>[] = [
  { key: 'received_at', label: '接收时间 (UTC+8)', valueType: 'datetime', displayValue: row => format(row.received_at) },
  { key: 'relative', label: '相对所选接收时刻', displayValue: neighborLabel },
  { key: 'role', label: '地址角色', displayValue: row => addressLabel(row.role) },
  { key: 'evidence', label: '证据', displayValue: () => '已提交事实索引' },
]
async function readFacts(row: HistoryIndexItem, combinedSelection?: HistorySelection) {
  const requested = combinedSelection ?? queryScope.value
  if (!requested || requested.kind !== 'QUICK_PING' || !row.capture_launch_id || row.session_id === null || row.task_id === null) return
  clearFacts(); detailScope.value = combinedSelection; factLoading.value = true
  const controller = factRequest = new AbortController()
  const prior = row.capture_launch_id === requested.launchId ? undefined : row.capture_launch_id
  try {
    const result = await getIntegerQuickPingHistory(requested.siteId, requested.launchId, String(row.task_id), String(row.session_id),
      { priorLaunchId: prior, receivedFrom: requested.from, receivedBefore: requested.before, limit: 3, signal: controller.signal })
    if (factRequest !== controller || !current(requested, controller)) return
    const target = quickPingHistoryTarget(result.target)
    const evidence = (result as typeof result & { evidence?: unknown }).evidence
    if (evidence !== undefined && evidence !== 'MANIFEST_BOUND_COMMITTED_FACTS' && evidence !== 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' && evidence !== 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED') throw new Error('历史事实证据无效')
    const selectedProbe = Array.isArray(result.facts) ? result.facts.find(fact => fact.probe_sequence === row.sequence
      && fact.received_at === row.received_at && exactHistoryReceiptTime(fact.received_at, row.received_utc)) : undefined
    if (!scopeMatches(result, requested) || result.model !== 'netconsole-v2-integer' || result.schema_version !== 1
      || integerQuickPingIdText(result.task_id) !== String(row.task_id) || integerQuickPingIdText(result.session_id) !== String(row.session_id)
      || result.prior_launch_id !== prior || !target || target.deviceId !== requested.deviceId || target.addressId !== requested.addressId || target.role !== requested.role
      || result.has_more !== false || result.next_cursor !== null || !Array.isArray(result.facts) || result.facts.length > 3
      || new Set(result.facts.map(fact => fact.probe_sequence)).size !== result.facts.length
      || result.facts.some(fact => {
        const utc = historyReceiptUtc(fact.received_at)
        return !(fact.probe_sequence === 0 || fact.probe_sequence === 1 || fact.probe_sequence === 2)
          || !utc || utc < requested.from || utc >= requested.before
          || (fact.outcome === 'REPLY' ? typeof fact.rtt_ms !== 'number' || !Number.isFinite(fact.rtt_ms) || fact.rtt_ms < 0 : fact.outcome !== 'NO_REPLY' || fact.rtt_ms !== null)
      })
      || !selectedProbe) throw new Error('历史事实范围不匹配')
    facts.value = result.facts; historicalAddress.value = target.approvedAddress
    factEvidence.value = evidence === 'MANIFEST_BOUND_COMMITTED_FACTS' ? 'copy' : evidence === 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' ? 'enrolled' : evidence === 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED' ? 'machine-return' : 'independent'
    const receipt = selectedProbe.raw_receipt_sha256
    if (enrolledHistory.value && !stoppedCopy.value && factEvidence.value === 'enrolled'
      && typeof receipt === 'string' && /^[a-f0-9]{64}$/.test(receipt)
      && integerQuickPingIdText(result.source_id) === String(row.source_id)
      && integerQuickPingIdText(result.generation_id) === String(row.generation_id)) {
      quickPingRawSelection.value = {
        scope: { siteId: requested.siteId, launchId: requested.launchId },
        reference: { task_id: String(row.task_id), collection_id: String(row.session_id), sequence: selectedProbe.probe_sequence,
          capture_launch_id: row.capture_launch_id, receipt_sha256: receipt },
      }
    }
  } catch { if (factRequest === controller && current(requested, controller)) factError.value = '历史采样事实需独立批准，当前不可读。' }
  finally { if (factRequest === controller) factLoading.value = false }
}
async function readQuickPingRaw() {
  const selection = quickPingRawSelection.value
  if (!selection || quickPingRawRequest) return
  const controller = quickPingRawRequest = new AbortController()
  quickPingRawLoading.value = true; quickPingRawError.value = false; quickPingRawPreview.value = undefined
  try {
    const bytes = await getV2QuickPingHistoryRawEvidence(selection.scope, selection.reference, controller.signal)
    if (quickPingRawRequest !== controller || !current(selection.scope, controller)) return
    quickPingRawPreview.value = { text: new TextDecoder().decode(bytes), bytes: bytes.length }
  } catch {
    if (quickPingRawRequest === controller && current(selection.scope, controller)) quickPingRawError.value = true
  } finally {
    if (quickPingRawRequest === controller) {
      quickPingRawRequest = undefined; quickPingRawLoading.value = false
    }
  }
}
async function saveQuickPingRaw() {
  const selected = quickPingRawSelection.value
  const stillCurrent = () => {
    const binding = trustedScope()
    return selected && visible && enrolledHistory.value && !stoppedCopy.value && quickPingRawSelection.value === selected
      && binding?.siteId === selected.scope.siteId && binding.launchId === selected.scope.launchId
  }
  if (!selected || quickPingRawSaving.value || !stillCurrent()) return
  quickPingRawSaving.value = true
  quickPingRawSaveNotice.value = ''
  try {
    const result = await downloadBackendResource(v2QuickPingHistoryRawDownloadRequest(selected.scope, selected.reference))
    if (stillCurrent()) quickPingRawSaveNotice.value = result.status === 'saved' ? '已核验并保存所选探针原文。'
      : result.status === 'cancelled' ? '已取消保存探针原文。'
      : result.status === 'started' ? '已发起保存，尚未确认完成。' : '探针原文保存失败，可重试。'
  } catch {
    if (stillCurrent()) quickPingRawSaveNotice.value = '探针原文保存失败，可重试。'
  } finally {
    quickPingRawSaving.value = false
  }
}
async function readHistoryFact(row: HistoryIndexItem, combinedSelection?: HistorySelection) {
  const requested = combinedSelection ?? queryScope.value
  if (requested?.kind === 'QUICK_PING') return readFacts(row, combinedSelection)
  if (!requested || requested.kind !== 'HEARTBEAT') return
  clearFacts(); detailScope.value = combinedSelection; factLoading.value = true
  const controller = factRequest = new AbortController()
  try {
    let fact: HeartbeatReplayFact
    let receipt: string | undefined
    if (stoppedCopy.value) {
      const copy = await getCopyHeartbeatFact(requested, row, controller.signal)
      fact = { ...copy, evidence: 'copy' }
    } else if (enrolledHistory.value) {
      const verified = await getEnrolledHeartbeatFact(requested, row, controller.signal)
      fact = { ...verified, evidence: verified.machine_return ? 'machine-return' : 'enrolled' }
      receipt = verified.raw_receipt_sha256
    } else {
      const result = await getIntegerHeartbeatFacts({ siteId: requested.siteId, launchId: requested.launchId }, controller.signal)
      const selected = result.facts.find(item => integerHeartbeatIdText(item.sequence) === integerHeartbeatIdText(row.sequence))
      if (integerHeartbeatIdText(row.run_id) !== integerHeartbeatIdText(result.run_id) || !selected
        || integerHeartbeatIdText(selected.site_id) !== requested.siteId
        || integerHeartbeatIdText(selected.source_id) !== integerHeartbeatIdText(row.source_id)
        || integerHeartbeatIdText(selected.generation_id) !== integerHeartbeatIdText(row.generation_id)
        || integerHeartbeatIdText(selected.device_id) !== requested.deviceId
        || integerHeartbeatIdText(selected.address_id) !== requested.addressId
        || selected.role !== requested.role
        || selected.received_at !== row.received_at
        || !exactHistoryReceiptTime(selected.received_at, row.received_utc)) throw new Error('当前 Heartbeat Facts 与所选历史身份不匹配')
      fact = { ...heartbeatDisplayFact(selected), evidence: 'independent' }
    }
    if (factRequest !== controller || !current(requested, controller)) return
    heartbeatFact.value = fact
    if (fact.evidence === 'enrolled' && receipt) heartbeatRawSelection.value = { requested, row, receipt }
  } catch { if (factRequest === controller && current(requested, controller)) factError.value = stoppedCopy.value ? '副本 Heartbeat 采样事实暂不可读。' : enrolledHistory.value ? 'Heartbeat 原始证据或已提交事实核验失败，未显示采样。' : '当前 Heartbeat 事实与所选历史记录不匹配，未显示采样。' }
  finally { if (factRequest === controller) factLoading.value = false }
}
async function readHeartbeatRaw() {
  const selected = heartbeatRawSelection.value
  if (!selected || heartbeatRawRequest) return
  const { requested, row, receipt } = selected
  const controller = new AbortController()
  if (!current(requested, controller)) return
  heartbeatRawRequest = controller
  heartbeatRawLoading.value = true
  heartbeatRawError.value = false
  heartbeatRawPreview.value = undefined
  try {
    const bytes = await getEnrolledHeartbeatRawEvidence(requested, row, receipt, controller.signal)
    if (heartbeatRawRequest !== controller || !current(requested, controller)) return
    heartbeatRawPreview.value = { text: new TextDecoder().decode(bytes), bytes: bytes.length }
  } catch {
    if (heartbeatRawRequest === controller && current(requested, controller)) heartbeatRawError.value = true
  } finally {
    if (heartbeatRawRequest === controller) {
      heartbeatRawRequest = undefined
      heartbeatRawLoading.value = false
    }
  }
}
function heartbeatDisplayFact(fact: IntegerHeartbeatFact): HeartbeatProbeFact {
  return { received_at: fact.received_at, probe_sequence: fact.probe_sequence, outcome: fact.outcome, rtt_ms: fact.rtt_ms, timeout_ms: fact.timeout_ms, observed_target: null }
}
function rowKey(row: HistoryIndexItem) { return historyObservationKey(row, queryScope.value?.kind === 'HEARTBEAT' ? 'HEARTBEAT' : 'QUICK_PING') }
const columns: NcTableColumn<HistoryIndexItem>[] = [
  { key: 'received_at', label: '接收时间 (UTC+8)', valueType: 'datetime', displayValue: row => format(row.received_at) },
  { key: 'kind', label: '来源', displayValue: () => kind.value === 'QUICK_PING' ? '快速 Ping' : 'Heartbeat' },
  { key: 'vehicle_location', label: '采样时关联车辆', displayValue: row => row.vehicle_location.status === 'MATCHED' ? row.vehicle_location.fleet_code : '未定位车辆' },
  { key: 'role', label: '地址角色', displayValue: row => addressLabel(row.role) },
  { key: 'evidence', label: '证据', displayValue: () => '已提交事实索引' },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: ['定位时间', '查看采样', '前后采样', '附近日志'] },
]
function formatNs(value: string) {
  const ns = BigInt(value), milliseconds = ns / 1_000_000n
  return `${format(new Date(Number(milliseconds)).toISOString())}${String(ns % 1_000_000n).padStart(6, '0')}`
}
function syslogRowKey(row: MappedSyslogFact) { return syslogObservationKey(row) }
function canReadSyslogRaw(row: MappedSyslogFact) {
  return syslogRawAvailable.value && !!row.origin && !!row.raw_evidence
}
async function readSyslogRaw(row: MappedSyslogFact) {
  const requested = queryScope.value, after = cursors.value[pageNumber.value]
  if (requested?.kind !== 'SYSLOG' || loading.value || syslogRawRequest || !canReadSyslogRaw(row)
    || !visibleSyslogItems.value.includes(row) || (after && !('received_ns' in after))) return

  focusObservation(syslogRowKey(row))
  const controller = syslogRawRequest = new AbortController()
  const stillCurrent = () => syslogRawRequest === controller && current(requested, controller)
  syslogRawLoading.value = true
  syslogRawResult.value = undefined
  syslogRawSaveNotice.value = ''
  try {
    const bytes = await readEnrolledSyslogRaw(requested, row, { after, limit: 32, signal: controller.signal })
    if (stillCurrent()) syslogRawResult.value = {
      status: 'loaded', text: new TextDecoder().decode(bytes), bytes: bytes.length, selection: requested, row, after,
    }
  } catch {
    if (stillCurrent()) syslogRawResult.value = { status: 'failed' }
  } finally {
    if (syslogRawRequest === controller) {
      syslogRawRequest = undefined
      syslogRawLoading.value = false
    }
  }
}
async function saveSyslogRaw() {
  const preview = syslogRawResult.value
  if (preview?.status !== 'loaded' || syslogRawSaving.value) return
  const { selection, row, after } = preview
  const stillCurrent = () => {
    const binding = trustedScope()
    return visible && !loading.value && binding?.siteId === selection.siteId && binding.launchId === selection.launchId
      && syslogRawResult.value === preview && queryScope.value === selection && cursors.value[pageNumber.value] === after
      && canReadSyslogRaw(row) && visibleSyslogItems.value.includes(row)
  }
  if (!stillCurrent()) return

  syslogRawSaving.value = true
  syslogRawSaveNotice.value = ''
  const failure = 'Syslog 原始报文保存失败，可重试。'
  try {
    const result = await downloadBackendResource(enrolledSyslogRawDownloadRequest(selection, row, { after, limit: 32 }))
    if (stillCurrent()) syslogRawSaveNotice.value = result.status === 'saved' ? '已核验并保存所选 Syslog 原始报文。'
      : result.status === 'cancelled' ? '已取消保存 Syslog 原始报文。'
      : result.status === 'started' ? '已发起保存，尚未确认完成。' : failure
  } catch {
    if (stillCurrent()) syslogRawSaveNotice.value = failure
  } finally {
    syslogRawSaving.value = false
  }
}
const syslogSourcePortLabel = t('ground.history.syslog_source_port', '实际来源端口')
const syslogReportedTimeLabel = t('ground.history.syslog_reported_time', '设备自报时间原文')
const syslogColumns: NcTableColumn<MappedSyslogFact>[] = [
  { key: 'received_ns', label: '接收时间 (UTC+8)', valueType: 'datetime', displayValue: row => formatNs(row.received_ns) },
  { key: 'source_ip', label: '实际来源 IP', valueType: 'ip' },
  { key: 'source_port', label: syslogSourcePortLabel, valueType: 'number' },
  { key: 'transport', label: '协议' },
  { key: 'origin', label: '采集来源', displayValue: row => row.origin === 'MACHINE_RETURN' ? '其他电脑回传' : row.origin === 'NATIVE_CAPTURE' ? '本机原生采集' : '已保存事实' },
  { key: 'reported_time_text', label: syslogReportedTimeLabel, showOverflowTooltip: true },
  { key: 'device_time_with_offset', label: '设备时间（原偏移）', displayValue: row => row.device_time_with_offset ?? '未确认' },
  { key: 'parse_state', label: '解析状态', displayValue: row => row.parse_state === 'PARSED' ? '已解析' : '未解释' },
  { key: 'message', label: '消息', valueType: 'description', showOverflowTooltip: true, displayValue: row => row.message ?? '未解析消息' },
  { key:'radio_event',label:'原始报文无线事件' },
]
const pageSyslogColumns = computed<NcTableColumn<MappedSyslogFact>[]>(() => [
  ...syslogColumns,
  { key:'actions',label:'操作',valueType:'actions',cellKind:'actions',actionLabels:syslogRawAvailable.value ? ['定位时间', '读取原始报文'] : ['定位时间'] },
])
const nearbyLogColumns: NcTableColumn<MappedSyslogFact>[] = [
  ...syslogColumns,
  { key: 'relative', label: '相对所选采样接收时刻', displayValue: row => nearbyLogAnchor.value ? nearbySyslogDelta(nearbyLogAnchor.value, row.received_ns) : '未知' },
]
async function reviewSelectedRange() {
  const requested = queryScope.value
  if (!requested || !visible || reviewing.value || loading.value || !(page.value || syslogPage.value)
    || (requested.kind === 'SYSLOG' && !pagedSyslog.value)) return
  const controller = reviewRequest = new AbortController()
  if (!current(requested, controller)) return
  rangeReviewKind.value = requested.kind
  const progress = (result: HistoryReviewResult) => {
    if (reviewRequest === controller && queryScope.value === requested && visible) rangeReview.value = result
  }
  // Existing API clients revalidate every cursor, row, exact selection and authority.
  if (requested.kind === 'SYSLOG') {
    await reviewHistoryRange<MappedSyslogFact, CopySyslogCursor>({
      readPage: (after, limit, signal) => (stoppedCopy.value ? getCopySyslogHistory : getEnrolledSyslogHistory)(requested, { after, limit, signal }),
      received: row => row.received_ns, cursorKey: cursor => `${cursor.received_ns}:${cursor.session_id}:${cursor.raw_stream_id}:${cursor.sequence}`,
      compareReceived: (left, right) => BigInt(left) < BigInt(right) ? -1 : BigInt(left) > BigInt(right) ? 1 : 0,
      pageSize: 64, signal: controller.signal, progress,
    })
  } else {
    await reviewHistoryRange<HistoryIndexItem, HistoryCursor>({
      readPage: (after, limit, signal) => getIntegerHistoryIndex(requested, { after, limit, signal }),
      received: row => row.received_utc, cursorKey: cursor => `${cursor.received_utc}:${cursor.collection_id}:${cursor.sequence}`,
      compareReceived: (left, right) => left.localeCompare(right),
      pageSize: 100, signal: controller.signal, progress,
    })
  }
  if (reviewRequest === controller) reviewRequest = undefined
}
const reviewStatusLabel = computed(() => ({
  RUNNING: '正在逐页核对', END_REACHED: '已到达本次分页末尾', ROW_LIMIT: '达到核对上限，剩余未核对',
  CANCELLED: '已停止核对，结果不完整', FAILED: '核对中断，结果不完整',
})[rangeReview.value?.status ?? 'RUNNING'])
const formatReviewTime = (value: string | null) => value === null ? '无已核对记录' : rangeReviewKind.value === 'SYSLOG' ? formatNs(value) : format(value)

async function copyCurrentPage() {
  const requested = queryScope.value, metadata = page.value, syslog = syslogPage.value, focus = focusedObservationKey.value
  if (!requested || !visible || loading.value || copying.value || !(metadata?.items.length || syslog?.items.length)) return
  const controller = new AbortController()
  if (!current(requested, controller)) return
  const device = selectedDevice.value?.name ?? '', catalogAddress = selectedAddress.value?.address ?? ''
  const commonHeaders = ['当前目录设备', '当前目录地址（不代表历史地址）', '证据']
  let text: string
  try {
    text = syslog ? historyPageClipboard([...commonHeaders, '接收时间（UTC+8）', '实际来源 IP', syslogSourcePortLabel, '协议', syslogReportedTimeLabel, '设备时间（原偏移）', '解析状态', '消息'],
      visibleSyslogItems.value.map(row => [device, catalogAddress,
        syslog.evidence === 'MANIFEST_BOUND_COMMITTED_FACTS' ? '整站副本已提交事实（仅保存映射）' : syslog.evidence === 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' ? '原始日志、任务及已提交事实对账' : '独立批准的单个已关段',
        formatNs(row.received_ns), row.source_ip, row.source_port, row.transport, row.reported_time_text, row.device_time_with_offset, row.parse_state, row.message]))
      : historyPageClipboard([...commonHeaders, '接收时间（UTC+8）', '来源', '地址角色'],
        visibleHistoryItems.value.map(row => [device, catalogAddress, '仅已提交事实索引', format(row.received_at), requested.kind === 'QUICK_PING' ? '快速 Ping' : 'Heartbeat', addressLabel(row.role)]))
  } catch { copyNotice.value = '当前页无法完整复制，未改变剪贴板。'; return }
  const ownsNotice = () => current(requested, controller) && queryScope.value === requested
    && page.value === metadata && syslogPage.value === syslog && focusedObservationKey.value === focus
  copying.value = true; copyNotice.value = ''
  try {
    const result = await getPlatformAdapter().writeClipboardText(text)
    if (ownsNotice())
      copyNotice.value = result.success ? (focus ? '已复制当前可见记录（控制字符已转义）' : '已复制当前页（仅当前可见结果，控制字符已转义）') : '复制当前页失败。'
  } catch { if (ownsNotice()) copyNotice.value = '复制当前页失败。' }
  finally { copying.value = false }
}
watch(kind, value => { if (value !== 'SYSLOG') unassociatedMode.value = false; else multiTargets.value=[] }, {flush:'sync'})
watch(meshEligibleCount,count=>{if(!count){multiMeshLocal.value=false;multiMeshPeer.value=false}}, {flush:'sync'})
watch(multiQueryTargets,()=>{multiQueryOpen.value=false;clearFacts();clearNearbyLogs()}, {flush:'sync'})
watch(multiTargets,()=>{exportGeneration+=1;exportNotice.value=''}, {flush:'sync'})
function toggleUnassociatedMode() {
  if (!pagedSyslog.value || !scope.value || kind.value !== 'SYSLOG') return
  clearHistory(); unassociatedMode.value = !unassociatedMode.value
}
watch([kind, deviceId, addressId], () => {
  collectionId.value = ''
  if (!prefilling) approvedReplay.value = undefined
}, { flush: 'sync' })
watch(deviceId, value => { if (!prefilling) { approvedPrefilled.value = false; void loadDevice(value) } }, { flush: 'sync' })
watch(canUseClosedAddresses, value => { if (!value) clearClosedAddresses() }, { flush: 'sync' })
watch(historyAddressScope, expected => loadHistoryAddresses(expected), { flush: 'sync' })
watch([kind, replayWindow], ([operation, window]) => {
  multiTargets.value = multiTargets.value.filter(({historyScope}) => !historyScope
    || (historyScope.kind === operation && historyScope.from === window?.from && historyScope.before === window?.before))
}, { flush: 'sync' })
watch(selection, () => { if (!prefilling) approvedPrefilled.value = false; if (!changingDrillRange) priorQueriedRange.value = undefined; clearHistory() }, { flush: 'sync' })
watch(() => [activeSiteContext.value?.siteId, activeSiteContext.value?.revision, siteContextState.value], () => { if (visible) void refresh() }, { flush: 'sync' })
onMounted(() => { visible = true; removeListener = onPlatformRuntimeStatusChanged(status => { if (status.state === 'ready' && visible) void refresh(); else reset() }); void refresh() })
onActivated(() => { if (!visible) { visible = true; void refresh() } })
onDeactivated(() => { visible = false; reset() })
onBeforeUnmount(() => { visible = false; removeListener?.(); reset() })
</script>

<template>
  <section class="playback-workspace" :aria-label="props.syslogOnly ? '完整 Syslog 历史查询' : '历史回放'">
    <header class="playback-heading"><h2>{{ props.syslogOnly ? '完整 Syslog 历史查询' : '运行回放' }}</h2><el-button :icon="Refresh" :loading="catalogLoading" @click="refresh">刷新</el-button></header>
    <div class="playback-toolbar">
      <span>{{ siteName }}</span>
      <el-select v-if="!props.syslogOnly" v-model="kind" aria-label="采集来源"><el-option label="快速 Ping" value="QUICK_PING" /><el-option label="Heartbeat" value="HEARTBEAT" /><el-option label="Syslog" value="SYSLOG" /></el-select>
      <span v-else>Syslog · 按设备、管理地址及时间范围查询</span>
      <el-button v-if="pagedSyslog && kind === 'SYSLOG'" @click="toggleUnassociatedMode">{{ unassociatedMode ? '返回已关联设备' : '查询未关联来源' }}</el-button>
      <template v-if="!unassociatedMode">
      <el-button v-if="enrolledHistory" :loading="locationLoading" :disabled="locationLoading" @click="loadLocationChoices">工程位置筛选</el-button>

      <el-select v-if="locationChoices && enrolledHistory" v-model="locationKey" aria-label="登记车站或区间" filterable @change="selectLocation">
        <el-option :label="locationAt ? '选择历史归属站点' : '不限当前工程位置'" value="" />
        <el-option v-for="item in locationChoices" :key="historyLocationKey(item)" :label="item.label" :value="historyLocationKey(item)" />
      </el-select>
      <el-input v-model="deviceSearch" maxlength="100" clearable placeholder="设备名称" aria-label="搜索设备" @keyup.enter="searchDevices" @clear="searchDevices" />
      <el-button :disabled="catalogLoading || !scope" @click="searchDevices">搜索设备</el-button>
      <el-select v-model="deviceId" filterable :disabled="catalogLoading || !scope" placeholder="选择设备" aria-label="设备"><el-option v-for="device in devices" :key="String(device.device_id)" :value="String(device.device_id)" :label="device.name + (device.retired ? '（已退役）' : '')" /></el-select>
      <el-button v-if="devicePage > 0" :disabled="catalogLoading" @click="browseDevices(devicePage - 1, deviceCursors[devicePage - 1])">上一批设备</el-button>
      <el-button v-if="deviceNext !== null" :disabled="catalogLoading" @click="browseDevices(devicePage + 1, deviceNext ?? undefined)">更多设备</el-button>
      <el-select v-model="addressId" :disabled="!selectableAddresses.length || catalogLoading" placeholder="选择管理地址" aria-label="管理地址">
        <el-option v-for="address in selectableAddresses" :key="String(address.address_id)" :value="String(address.address_id)"
          :label="('address_closed' in address ? '历史地址' : addressLabel(address.role)) + ' · ' + address.address
            + ('closed_at_ns' in address || ('address_closed' in address && address.address_closed) ? '（已关闭）' : '')" />
      </el-select>
      <el-button v-if="addressNext !== null" :disabled="catalogLoading" @click="loadDevice(deviceId, addressNext ?? undefined)">更多管理地址</el-button>
      <el-button v-if="canUseClosedAddresses && (!closedAddresses || closedAddressNext !== null || closedAddressError)"
        data-testid="ground-closed-addresses" :loading="closedAddressLoading" :disabled="catalogLoading || closedAddressLoading" @click="loadClosedAddresses">
        {{ closedAddressError ? '重试读取历史地址' : closedAddressNext !== null ? '更多历史地址' : '查看历史地址' }}
      </el-button>
      <span v-if="closedAddressError" role="alert">历史管理地址未能核实。</span>
      <span v-else-if="closedAddresses?.length === 0" role="status">暂无已关闭的管理地址。</span>
      <el-input v-if="kind !== 'SYSLOG'" v-model="collectionId" maxlength="19" clearable :placeholder="kind === 'HEARTBEAT' ? '运行 ID（可选）' : '会话 ID（可选）'" :aria-label="kind === 'HEARTBEAT' ? '运行 ID' : '会话 ID'" />
      </template>
      <template v-if="kind === 'SYSLOG' && pagedSyslog && !unassociatedMode">
        <el-input v-model="syslogRunId" maxlength="19" clearable :placeholder="t('ground.history.syslog_run', 'Syslog 运行 ID')" :aria-label="t('ground.history.syslog_run', 'Syslog 运行 ID')" />
        <el-input v-model="syslogSessionId" maxlength="19" clearable :placeholder="t('ground.history.syslog_session', 'Syslog 原始会话 ID')" :aria-label="t('ground.history.syslog_session', 'Syslog 原始会话 ID')" />
      </template>
      <el-date-picker v-model="range" type="datetimerange" start-placeholder="开始时间" end-placeholder="结束时间" />
      <el-date-picker v-if="enrolledHistory && !unassociatedMode && (locationChoices || locationAt)"
        v-model="locationTime" type="datetime" placeholder="归属时点（可选）" aria-label="工程归属时点" @change="changeLocationTime" />
      <template v-if="syslogFilterAvailable">
        <el-select v-model="syslogProtocol" aria-label="Syslog 接收协议"><el-option label="全部协议" value="" /><el-option label="TCP" value="TCP" /><el-option label="UDP" value="UDP" /></el-select>
        <el-input v-model="syslogKeyword" clearable maxlength="128" placeholder="日志关键词（区分大小写）" aria-label="Syslog 日志关键词" />
        <el-button v-if="syslogFilterActive" @click="syslogProtocol='';syslogKeyword=''">清除日志筛选</el-button>
      </template>
      <el-button v-if="!unassociatedMode" type="primary" :disabled="!selection || catalogLoading" :loading="loading" @click="query">查询回放</el-button>
      <el-button v-if="enrolledHistory && !unassociatedMode" :disabled="!singleReplayTargets.length || catalogLoading" @click="openSingleReplay">播放所选地址历史</el-button>
      <el-button v-if="!unassociatedMode && pagedSyslog" :disabled="!combinedTarget || catalogLoading" @click="openCombined">多来源时间轴</el-button>
      <el-button v-if="selectedSyslogExport" :disabled="catalogLoading || exporting" :loading="exporting"
        data-testid="export-selected-syslog-messages" @click="exportSelectedSyslogMessages">导出所选地址原始日志/Facts</el-button>
      <el-button v-if="exportSelection" :disabled="catalogLoading || exporting || (exportSelection.operation === 'SYSLOG' && !syslogSiteExportConfirmed)" :loading="exporting" @click="exportV2History">{{ exportSelection.operation === 'SYSLOG' ? '导出整站 Syslog Raw/Facts' : '导出 V2 Raw/Facts' }}</el-button>
      <el-button v-if="canRestoreQueriedRange" :disabled="loading" @click="restoreQueriedRange">返回上次查询区间</el-button>
    </div>
    <p v-if="syslogIdentityFilterInvalid && !unassociatedMode" class="playback-boundary" role="alert">请输入有效的正整数 ID，或留空不限制。</p>
    <p v-else-if="syslogIdentityFilterActive && !unassociatedMode" class="playback-boundary">运行和原始会话筛选仅用于此回放及逐页核对，不支持导出 Raw/Facts。清空筛选可恢复原有整站导出。</p>
    <p v-if="pagedSyslog && kind !== 'SYSLOG' && collectionId" class="playback-boundary" role="status">{{ t('ground.history.combined_collection_scope', '运行或会话 ID 仅筛选当前探测来源。清空 ID 后可打开多来源时间轴。') }}</p>
    <p v-if="exporting" class="playback-boundary" role="status" data-testid="ground-history-export-pending">{{ t('ground.history.export_pending', '导出仍在进行。如已打开保存对话框，请先完成或取消。') }}</p>
    <section v-if="multiEnabled" class="playback-boundary" aria-label="多地址连续时间范围导出">
      <el-button :disabled="!canAddMulti" @click="addMultiTarget">加入多地址范围</el-button>
      <el-button v-if="location" :disabled="locationAddressLoading" @click="loadLocationAddresses()">按工程范围选择管理地址</el-button>
      <section v-if="locationAddressOpen && location" aria-label="工程范围管理地址">
        <p>{{location.label}} · 最多勾选 16 个管理地址。</p>
        <label>地址角色
          <select v-model="locationAddressRole" @change="loadLocationAddresses()" :disabled="locationAddressLoading">
            <option value="">主备均列出</option><option value="PRIMARY">仅主管理地址</option><option value="BACKUP">仅备用管理地址</option>
          </select>
        </label>
        <el-button @click="clearLocationAddresses()">关闭地址候选</el-button>
        <p v-if="locationAddressError" role="alert">{{locationAddressError}}</p>
        <p v-if="locationAddressLoading">读取设备地址…</p>
        <p v-if="!locationAddresses.length && !locationAddressLoading && !locationAddressError">当前筛选没有已登记管理地址。</p>
        <div v-for="row in locationAddresses" :key="String(row.address_id)">
          <label><input type="checkbox" :checked="hasLocationAddress(row)" :disabled="locationAddressLoading || exporting || (!hasLocationAddress(row) && multiTargets.length>=16)"
            @change="toggleLocationAddress(row)"/> {{row.name}}{{row.retired?'（已退役）':''}} · {{addressLabel(row.role)}} · {{row.address}}{{row.address_closed?'（已关闭）':''}}</label>
        </div>
        <el-button :disabled="locationAddressLoading || locationAddressPage===0" @click="loadLocationAddresses(locationAddressCursors[locationAddressPage-1],locationAddressPage-1)">上一批工程地址</el-button>
        <span>第 {{locationAddressPage+1}} 页</span>
        <el-button :disabled="locationAddressLoading || locationAddressNext===null" @click="loadLocationAddresses(locationAddressNext??undefined,locationAddressPage+1)">下一批工程地址</el-button>
      </section>
      <span> 已选 {{multiTargets.length}} / 16 个明确管理地址；按上方来源、共同接收时间窗导出，不包含其他地址。</span>
      <ul v-if="multiTargets.length">
        <li v-for="(target,index) in multiTargets" :key="target.deviceId+':'+target.addressId">
          {{target.name}} · {{addressLabel(target.role)}} · {{target.address}}{{target.addressClosed?'（已关闭）':''}}
          <el-button :disabled="exporting" @click="removeMultiTarget(index)">移除</el-button>
        </li>
      </ul>
      <template v-if="multiTargets.length">
        <label><input v-model="multiOtherProbe" type="checkbox" data-testid="multi-other-probe"/> 同时查询{{kind==='QUICK_PING'?' Heartbeat':' 快速 Ping'}}索引</label>
        <label><input v-model="multiSyslog" type="checkbox" data-testid="multi-syslog"/> 同时查询已映射 Syslog（含真实无线事件）</label>
        <template v-if="meshEligibleCount">
          <label><input v-model="multiMeshLocal" type="checkbox" data-testid="multi-mesh-local"/> 查询已选 MR/AC 地址的本机 Mesh-Link 观测</label>
          <label><input v-model="multiMeshPeer" type="checkbox" data-testid="multi-mesh-peer"/> 查询已选 MR/AC 地址的其他电脑回传观测（需停止采集）</label>
          <p>仅选定且登记类型明确的 {{meshEligibleCount}} 个 MR/AC 地址适用，不自动扩至关联设备；最多 8 个 Mesh-Link 地址/来源组合。</p>
          <p v-if="meshBudgetExceeded" role="alert">Mesh-Link 查询超出 8 个地址/来源组合，缩小明确范围后重试。</p>
        </template>
        <p>附加 Syslog 和 Mesh-Link 仅影响查询时间轴，不会纳入探测导出。快速 Ping 与 Heartbeat 可选择联合完整范围导出。</p>
      </template>
      <p v-if="multiTargets.length && collectionId" role="status">{{ t('ground.history.multi_collection_scope', '运行或会话 ID 仅用于单地址。清空 ID 后可查询或导出多地址。') }}</p>
      <el-button v-if="multiTargets.length" :disabled="!multiExportSelection || catalogLoading || meshBudgetExceeded" @click="queryMulti">查询多地址时间轴</el-button>
      <el-button v-if="multiTargets.length" :disabled="!multiExportSelection || catalogLoading || exporting" :loading="exporting" @click="exportMultiHistory(false)">导出所选多地址 Raw/Facts</el-button>
      <el-button v-if="multiTargets.length" :disabled="!multiExportSelection || catalogLoading || exporting" :loading="exporting" @click="exportMultiHistory(true)">联合导出快速 Ping + Heartbeat</el-button>
      <p v-if="multiTargets.length">先停止采集再导出。全部范围统一核验证据；不会将已显示页或部分成功记录冒充完整导出。无事实记录不代表丢包；工程归属不代表历史位置。</p>
    </section>
    <GroundNativeMultiAddressHistory v-if="singleReplayOpen && singleReplayTargets.length" :targets="singleReplayTargets" @detail="readHistoryFact" @nearby="showNearbyLogs" @loss-context="showLossContext" @clear-detail="clearFacts();clearNearbyLogs()" />
    <GroundNativeMultiAddressHistory v-if="multiQueryOpen && multiQueryTargets.length" :targets="multiQueryTargets" @detail="readHistoryFact" @nearby="showNearbyLogs" @loss-context="showLossContext" @clear-detail="clearFacts();clearNearbyLogs()" />
    <GroundNativeCombinedHistory v-if="combined && combinedTarget && pagedSyslog" :target="combinedTarget" :copied="stoppedCopy" :mr-eligible="selectedDevice?.kind === 'mr'" :ac-eligible="selectedDevice?.kind === 'ac'" :detail-loading="factLoading || quickPingRawLoading" @detail="readHistoryFact" @clear-detail="clearFacts" />
    <GroundCopyUnassociatedSyslog v-if="unassociatedMode && pagedSyslog && scope" :scope="scope" :range="range" :enrolled="enrolledHistory" />
    <label v-if="exportSelection?.operation === 'SYSLOG'" class="playback-boundary">
      <input v-model="syslogSiteExportConfirmed" type="checkbox" data-testid="confirm-site-syslog-export" :disabled="exporting" />
      确认导出 {{ siteName }} 所选时间范围内整站已对账的 Syslog Raw/Facts，不限当前回放所选设备、地址或可见页。
    </label>
    <p v-if="syslogFilterActive" class="playback-boundary">筛选仅查询已提交 Facts 的日志字段（字面匹配，区分大小写），不是原始字节搜索。完整地址/整站导出及回放请先清除筛选。</p>
    <p v-if="selectedSyslogExport" class="playback-boundary">先停止采集再导出。所选地址导出逐条核对原始报文及已提交事实，严格按所选时间范围，不扩大至其他地址或整封段；最多 4096 条、32 MiB，超限请缩小范围，不保存部分结果。</p>
    <p v-if="enrolledHistory && exportSelection" class="playback-boundary">按实际接收时间导出全部选定范围内已提交且原始证据完整的事实；不代表枚举未提交或缺失记录。整站 Syslog 原始封段及快速 Ping 完整运行不可拆分，若边界截断，请扩大时间范围后重试。超出文件或记录上限时不会保存部分结果。</p>
    <p v-else-if="stoppedCopy && exportSelection?.operation === 'SYSLOG'" class="playback-boundary">按实际接收时间导出副本内已提交且原始证据完整的 Syslog。时间边界须包含完整原始封段，超出文件或记录上限时请缩小时间范围。</p>
    <p v-if="locationError" role="alert">{{locationError}}</p>
    <p v-if="locationAt && !unassociatedMode" class="playback-boundary" role="status">
      按所选时点已记录的设备工程归属筛选。回放时间窗须落在已确认的归属时段内。
      <template v-if="locationChoices?.length === 0">此时点没有已确认的站点归属。</template>
      <template v-else-if="location && (selectedDevice || multiTargets.length) && !selection && !multiExportSelection">请核对所选地址和回放时间窗。</template>
    </p>
    <p v-else-if="locationChoices && !unassociatedMode" class="playback-boundary">工程位置筛选依据当前登记关系。车站筛选组织树内设备，区间筛选明确登记的 FIT-AP。{{ location ? '当前选择：' + location.label + '。' : '' }}选择归属时点可按已记录的设备历史归属筛选。</p>
    <p v-if="approvedPrefilled" class="playback-boundary">已选定当前局点独立登记的历史范围，可直接查询或搜索其他设备；实际查询仍按已批准范围核验。</p>
    <p v-if="historyAddressRequest" class="playback-boundary" role="status">正在核实所选时间范围的历史地址。</p>
    <p v-else-if="historyAddressFailed" class="playback-boundary" role="alert">未能核实历史地址。<el-button link @click="loadHistoryAddresses()">重试</el-button></p>
    <p v-else-if="selectedHistoricalAddresses.length > 1" class="playback-boundary" role="status">此地址在所选时间范围内有两个历史角色，请缩短时间范围。</p>
    <p v-else-if="historyAddresses && (historyAddresses.size === 0 || (addressId && !selectedHistoricalAddresses.length))" class="playback-boundary" role="status">所选时间范围内没有已提交的历史观测。</p>
    <p v-else-if="selectedHistoricalAddresses.length === 1 && !replayRole" class="playback-boundary" role="alert">历史地址与当前目录记录不一致。</p>
    <p v-if="replayRole && selectedCatalogAddress && replayRole !== selectedCatalogAddress.role" class="playback-boundary" role="status">
      {{ approvedRole ? '已批准的历史角色为' : '所选时段的历史角色为' }}{{ addressLabel(replayRole) }}，当前目录角色为{{ addressLabel(selectedCatalogAddress.role) }}。
    </p>
    <p class="playback-boundary">历史回放只读已落盘数据；时间选择器按本机时区，列表以北京时间显示，时间范围最长 31 天，结束时间不含在查询内。索引仅列出已提交事实，不枚举仅原始输出或缺失记录，不能据此推断丢包、在线状态或历史 IP。</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p class="playback-boundary" role="status" data-testid="native-history-page-loading">{{ loading && pageRetry ? t('ground.history.page_loading', '正在读取第 {page} 页…').replace('{page}', String(pageRetry.index + 1)) : '' }}</p>
    <el-button v-if="pageRetry && error" data-testid="native-history-page-retry" @click="retryPage">重试当前页</el-button>
    <p v-if="copyNotice" class="playback-boundary" role="status">{{ copyNotice }}</p>
    <p v-if="exportNotice" class="playback-boundary" role="status">{{ exportNotice }}</p>
    <section v-if="markerDomain" class="track" aria-label="本页事实接收时间定位">
      <p class="playback-boundary">仅当前已核验页的真实接收时间标记（{{ pageMarkers.length }} 条），不代表连续采集、在线状态或完整历史。点击标记聚焦该条；同一接收时刻可能有多条，可从列表精确定位。<template v-if="queryScope?.kind === 'SYSLOG'">图示按毫秒定位，日志列表保留实际纳秒时间。</template></p>
      <HistoryV2TimeNavigator :full-start="markerDomain.start" :full-end="markerDomain.end" :viewport="null" :selected-time="focusedTime" :events="pageMarkers" markers-only @select-event="focusObservation" />
      <div class="timeline-controls">
        <el-button :disabled="!pageTimeWindow || loading" @click="drillToWindow(pageTimeWindow)">查询本页起止时间</el-button>
        <template v-if="focusedObservationKey"><span>已聚焦本页一条记录</span><el-button @click="clearObservationFocus">显示本页全部</el-button>
          <el-button :disabled="!focus30sWindow || loading" @click="drillToWindow(focus30sWindow)">查询记录前后30秒</el-button><el-button :disabled="!focus5mWindow || loading" @click="drillToWindow(focus5mWindow)">查询记录前后5分钟</el-button>
        </template>
      </div>
      <p class="playback-boundary">时间钻取从第一页重新查询所选子区间，不把本页记录当作完整区间。可在同次局点会话返回上次已查询区间；仍重新核验读取批准。</p>
    </section>
    <section v-if="page" aria-label="历史时间轴" class="playback-results">
      <p class="playback-boundary">{{ selectedDevice?.name }} · {{ selectedCatalogAddress ? '当前目录' : '历史地址' }} {{ selectedAddress?.address }}；历史身份以持久记录为准。</p>
      <NcDataTable table-id="ground-native-history-timeline" route-key="rail.ground-history-playback" :data="visibleHistoryItems" :columns="columns" :row-key="rowKey" max-height="360" empty-text="当前条件没有已提交事实" auto-height>
        <template #cell-actions="{ row }"><el-button link type="primary" @click.stop="focusObservation(rowKey(row))">定位时间</el-button><el-button v-if="kind === 'QUICK_PING' || kind === 'HEARTBEAT'" link type="primary" :loading="factLoading" @click="readHistoryFact(row)">查看采样</el-button><span v-else>事实明细暂未接管</span><el-button link type="primary" @click="showNeighbors(row)">前后采样</el-button><el-button link type="primary" @click="showNearbyLogs(row)">附近日志</el-button></template>
      </NcDataTable>
      <div class="timeline-controls"><el-button :disabled="loading || copying || !page.items.length" @click="copyCurrentPage">{{ focusedObservationKey ? '复制当前可见记录' : '复制当前页' }}</el-button><el-button :disabled="loading || pageNumber === 0" @click="readPage(pageNumber - 1, cursors[pageNumber - 1])">上一页</el-button><span>第 {{ pageNumber + 1 }} 页</span><el-button :disabled="loading || !page.has_more || page.next_cursor === null" @click="readPage(pageNumber + 1, page.next_cursor ?? undefined)">下一页</el-button></div>
    </section>
    <section v-if="nearbyLogAnchor || nearbyLogError" class="track" aria-label="同地址附近 Syslog">
      <h3>同地址附近 Syslog</h3>
      <template v-if="nearbyLogSide">
        <p class="playback-boundary"><strong>{{ nearbyLogSide === 'before' ? t('ground.quality.logs_before', '段前 Syslog') : t('ground.quality.logs_after', '段尾及之后 Syslog') }}</strong></p>
        <p v-if="nearbyLogScope" class="playback-boundary"><time :datetime="nearbyLogScope.from">{{ nearbyLogScope.from }}</time> → <time :datetime="nearbyLogScope.before">{{ nearbyLogScope.before }}</time> · {{ t('ground.quality.logs_scope', '仅查询同一保存设备和地址在此接收时间窗内的日志（不含结束）。Syslog 无历史地址角色，时间相近不代表因果。') }}</p>
        <p v-else role="status">{{ t('ground.quality.logs_empty_scope', '所选时间范围内，该侧没有可查询的时间。') }}</p>
      </template>
      <p v-else-if="nearbyLogAnchor" class="playback-boundary">所选采样接收时间：{{ format(nearbyLogAnchor.received_at) }}（UTC+8）。仅按保存的同设备、同地址及前后 5 秒的实际接收时间筛选（结束不含），裁剪至原查询范围；Syslog 不包含历史地址角色，不推断无线事件、因果或持续丢包。</p>
      <el-button @click="clearNearbyLogs">关闭附近日志</el-button>
      <p v-if="nearbyLogLoading" class="playback-boundary" role="status">正在读取独立批准的 Syslog 日志</p>
      <el-alert v-if="nearbyLogError" :title="nearbyLogError" type="warning" :closable="false" />
      <el-button v-if="nearbyLogRetry" data-testid="nearby-syslog-retry" @click="readNearbyLogPage(nearbyLogRetry.index, nearbyLogRetry.after)">{{ t('common.retry', '重试') }}</el-button>
      <template v-if="nearbyLogPage">
        <p v-if="nearbyLogPage.evidence === 'MANIFEST_BOUND_COMMITTED_FACTS'" class="playback-boundary">整站副本已验证清单内已提交且有保存映射的日志；未重新核验源站 Raw，不覆盖未知映射。</p>
        <p v-else-if="nearbyLogPage.evidence === 'ENROLLED_TASKS_RAW_FACTS_RECONCILED'" class="playback-boundary">已核对原始日志、回执、停止证明、任务及已提交映射事实；不推断历史地址角色或因果。</p>
        <p v-else class="playback-boundary">源站仅当前独立批准的一个已关段，最多 64 条；无匹配不代表其他时间或段没有事件。</p>
        <NcDataTable table-id="ground-native-history-nearby-syslog" route-key="rail.ground-history-playback" :data="nearbyLogPage.items" :columns="nearbyLogColumns" :row-key="syslogRowKey" max-height="260" empty-text="当前批准范围内没有匹配映射事实" auto-height />
        <div v-if="pagedSyslog" class="timeline-controls"><el-button :disabled="nearbyLogLoading || nearbyLogPageNumber === 0" @click="readNearbyLogPage(nearbyLogPageNumber - 1, nearbyLogCursors[nearbyLogPageNumber - 1])">附近日志上一页</el-button><span>附近日志第 {{ nearbyLogPageNumber + 1 }} 页</span><el-button :disabled="nearbyLogLoading || !nearbyLogPage.has_more || nearbyLogPage.next_cursor === null" @click="readNearbyLogPage(nearbyLogPageNumber + 1, nearbyLogPage.next_cursor ?? undefined)">附近日志下一页</el-button></div>
      </template>
    </section>
    <section v-if="neighborAnchor || neighborError" class="track" aria-label="同地址相邻采样">
      <h3>同地址相邻采样</h3>
      <p v-if="neighborAnchor" class="playback-boundary">所选记录接收时间：{{ format(neighborAnchor.received_at) }}（UTC+8）。仅查询当前设备、同管理地址、同采集来源的前后 5 秒内已提交索引，并裁剪至原查询范围。不代表因果关联或连续丢包，当前页也可能尚未包含所选记录。</p>
      <el-button @click="clearNeighbors">关闭相邻采样</el-button>
      <p v-if="neighborLoading" class="playback-boundary" role="status">正在读取相邻索引</p>
      <el-alert v-if="neighborError" :title="neighborError" type="warning" :closable="false" />
      <el-button v-if="neighborRetry" data-testid="neighbor-samples-retry" @click="readNeighborPage(neighborRetry.index, neighborRetry.after)">{{ t('common.retry', '重试') }}</el-button>
      <template v-if="neighborPage">
        <NcDataTable table-id="ground-native-history-neighbors" route-key="rail.ground-history-playback" :data="neighborPage.items" :columns="neighborColumns" :row-key="rowKey" max-height="260" empty-text="该范围没有已提交索引" auto-height />
        <div class="timeline-controls"><el-button :disabled="neighborLoading || neighborPageNumber === 0" @click="readNeighborPage(neighborPageNumber - 1, neighborCursors[neighborPageNumber - 1])">相邻上一页</el-button><span>相邻第 {{ neighborPageNumber + 1 }} 页</span><el-button :disabled="neighborLoading || !neighborPage.has_more || neighborPage.next_cursor === null" @click="readNeighborPage(neighborPageNumber + 1, neighborPage.next_cursor ?? undefined)">相邻下一页</el-button></div>
      </template>
    </section>
    <section v-if="syslogPage" aria-label="Syslog 历史时间轴" class="playback-results">
      <p v-if="syslogPage.evidence === 'MANIFEST_BOUND_COMMITTED_FACTS'" class="playback-boundary">整站副本已验证清单内的已提交 Syslog 事实，仅枚举选定设备与地址的已保存映射；不包含未知映射，不推断历史地址角色或无线事件，未重新验证源站 Raw。</p>
      <p v-if="'filter' in syslogPage && syslogPage.filter" class="playback-boundary" data-testid="syslog-history-active-filter">当前结果全部页使用协议 {{ syslogPage.filter.transport || '不限' }}，日志关键词 {{ syslogPage.filter.keyword || '不限' }}。</p>
      <p v-if="syslogPage.evidence === 'ENROLLED_TASKS_RAW_FACTS_RECONCILED'" class="playback-boundary">已核对原始日志、回执、停止证明、任务及已提交映射事实。回传记录核对原始源站封段及本机映射，不是本机原生采集。仅查询选定设备、地址和接收时间，不包含未知映射；无线事件仅来自原始报文核证，不推断链路状态或因果。</p>
      <p v-else-if="!pagedSyslog" class="playback-boundary">仅读取当前独立批准的一个已关段 Syslog 段（最多 64 条），并按保存的设备/地址身份、接收时间筛选；不代表整站历史，无匹配不代表没有其他事件。</p>
      <NcDataTable table-id="ground-native-syslog" route-key="rail.ground-history-playback" :data="visibleSyslogItems" :columns="pageSyslogColumns" :row-key="syslogRowKey" max-height="360" empty-text="当前条件没有匹配的已提交事实" auto-height>
        <template #cell-radio_event="{row}"><V2SyslogRadioEventCell :event="row.radio_event" /></template>
        <template #cell-actions="{row}">
          <el-button link type="primary" @click.stop="focusObservation(syslogRowKey(row))">定位时间</el-button>
          <el-button v-if="canReadSyslogRaw(row)" link type="primary" :disabled="syslogRawLoading" :loading="syslogRawLoading"
            data-testid="syslog-history-raw-read" @click.stop="readSyslogRaw(row)">读取原始报文</el-button>
        </template>
      </NcDataTable>
      <p v-if="syslogRawResult?.status === 'failed'" role="alert">所选 Syslog 原始报文核验失败，可重试。</p>
      <template v-else-if="syslogRawResult?.status === 'loaded'">
        <p>已核证 {{ syslogRawResult.bytes }} 字节 · UTF-8 预览</p>
        <pre class="history-raw-preview" data-testid="syslog-history-raw-preview">{{ syslogRawResult.text }}</pre>
        <el-button v-if="trustedScope()" link :disabled="syslogRawSaving || loading" :loading="syslogRawSaving"
          data-testid="syslog-history-raw-save" @click="saveSyslogRaw">另存原始报文</el-button>
        <p v-if="syslogRawSaveNotice" role="status" data-testid="syslog-history-raw-save-status">{{ syslogRawSaveNotice }}</p>
      </template>
      <div class="timeline-controls"><el-button :disabled="loading || copying || !syslogPage.items.length" @click="copyCurrentPage">{{ focusedObservationKey ? '复制当前可见记录' : '复制当前页' }}</el-button><el-button :disabled="loading || pageNumber === 0" @click="readPage(pageNumber - 1, cursors[pageNumber - 1])">上一页</el-button><span>第 {{ pageNumber + 1 }} 页</span><el-button :disabled="loading || !syslogPage.has_more || syslogPage.next_cursor === null" @click="readPage(pageNumber + 1, syslogPage.next_cursor ?? undefined)">下一页</el-button></div>
    </section>
    <section v-if="page || (syslogPage && pagedSyslog) || rangeReview" class="track" aria-label="所选范围核对">
      <h3>所选范围核对</h3>
      <p class="playback-boundary">按当前设备、地址及时间范围{{ syslogFilterActive || syslogIdentityFilterActive ? '（含当前日志筛选）' : '' }}从第一页逐页核对，最多 {{ MAX_HISTORY_REVIEW_ROWS }} 条；仅核对已提交{{ queryScope?.kind === 'SYSLOG' ? '映射事实' : '事实索引' }}，不保留整个结果集，不推断缺失记录或丢包。{{ stoppedCopy ? '整站副本按已验证清单读取。' : '源站逐页独立核验，不是一个固定快照。' }} <template v-if="!syslogIdentityFilterActive">Heartbeat / Syslog 可另行导出已完成 Tasks 对账的 V2 Raw/Facts 文件；{{ enrolledHistory ? '源站已登记的快速 Ping 完整运行也可导出。' : '快速 Ping 暂不提供整段文件导出。' }}</template></p>
      <el-button :disabled="reviewing || loading || !(page || syslogPage)" @click="reviewSelectedRange">核对所选范围</el-button>
      <el-button v-if="reviewing" @click="reviewRequest?.abort()">停止核对</el-button>
      <div v-if="rangeReview" role="status" class="playback-boundary">
        <div>{{ reviewStatusLabel }} · 已核对 {{ rangeReview.pages }} 页 / {{ rangeReview.rows }} 条</div>
        <div>最早已核对接收时间（UTC+8）：{{ formatReviewTime(rangeReview.first) }}</div>
        <div>最近已核对接收时间（UTC+8）：{{ formatReviewTime(rangeReview.last) }}</div>
      </div>
    </section>
    <p v-else-if="syslogPage" class="playback-boundary">当前源站 Syslog 仅获单个已关段读取批准；V2 文件导出只接受持久 History 中逐条完成 Tasks/Raw/Facts 对账的范围。</p>
    <el-alert v-if="factError" :title="factError" type="warning" :closable="false" />
    <section v-if="probeChart" class="track" aria-label="已确认探测样本图">
      <h3>已确认探测样本图</h3>
      <p class="playback-boundary">{{ heartbeatFact ? '仅所选已提交的一个 Heartbeat 探测。' : '仅所选完整的三个快速 Ping 探测。' }} 各点是实际接收时间与已确认结果，不连线、不推断未观测时段或整体丢包率。</p>
      <QuickPingChart :rows="probeChart.rows" :interval-ms="0" :active="true" :start="probeChart.start" :end="probeChart.end" discrete-samples />
    </section>
    <p v-else-if="facts.length" class="playback-boundary">当前选定范围内采样事实不完整或接收时间无法区分；仅显示已核验明细，不绘制推测曲线。</p>
    <section v-if="heartbeatFact" class="track" aria-label="Heartbeat 采样明细">
      <h3>Heartbeat 采样明细</h3><p class="playback-boundary">{{ heartbeatFact.evidence === 'copy' ? '整站副本已验证清单内的已提交事实，未重新验证源站 Raw。' : heartbeatFact.evidence === 'enrolled' ? '已核对原始日志、回执、任务及已提交事实。' : heartbeatFact.evidence === 'machine-return' ? '已核对其他电脑回传原始数据、源回执、映射身份及本地任务；非本机原生采集。' : '当前运行已提交事实；Current Facts 未保存实际探测地址。' }}</p>
      <el-descriptions :column="2" border><el-descriptions-item label="接收时间">{{ format(heartbeatFact.received_at) }}</el-descriptions-item><el-descriptions-item label="实际探测地址">{{ heartbeatFact.observed_target || 'Current Facts 未记录' }}</el-descriptions-item><el-descriptions-item label="探测结果">{{ heartbeatFact.outcome === 'REPLY' ? '收到回复' : '未收到回复' }}</el-descriptions-item><el-descriptions-item label="RTT (ms)">{{ heartbeatFact.rtt_ms ?? '未知' }}</el-descriptions-item><el-descriptions-item label="超时设置 (ms)">{{ heartbeatFact.timeout_ms }}</el-descriptions-item></el-descriptions>
      <el-button v-if="heartbeatRawSelection" link :disabled="heartbeatRawLoading" :loading="heartbeatRawLoading" data-testid="heartbeat-history-raw-read" @click="readHeartbeatRaw">读取原始报文</el-button>
      <p v-if="heartbeatRawError" role="alert">所选 Heartbeat 原始报文核验失败。</p>
      <template v-if="heartbeatRawPreview">
        <p>已核证 {{ heartbeatRawPreview.bytes }} 字节 · UTF-8 预览</p>
        <pre class="history-raw-preview" data-testid="heartbeat-history-raw-preview">{{ heartbeatRawPreview.text }}</pre>
      </template>
    </section>
    <section v-if="facts.length" class="track" aria-label="快速 Ping 采样明细">
      <h3>快速 Ping 采样明细</h3><p class="playback-boundary">历史地址：{{ historicalAddress ?? '未保留字面 IP' }}；{{ factEvidence === 'copy' ? '整站副本已验证清单内的已提交事实，未重新验证源站 Raw。' : factEvidence === 'enrolled' ? '已核对原始日志、回执、任务及已提交事实。' : factEvidence === 'machine-return' ? '已核对其他电脑回传原始三探针、完成证明及本地映射任务；非本机原生采集。' : '仅显示独立核验的样本。' }}</p>
      <el-table :data="facts" size="small"><el-table-column label="接收时间"><template #default="{ row }">{{ format(row.received_at) }}</template></el-table-column><el-table-column label="探测结果"><template #default="{ row }">{{ row.outcome === 'REPLY' ? '收到回复' : '未收到回复' }}</template></el-table-column><el-table-column label="RTT (ms)"><template #default="{ row }">{{ row.rtt_ms ?? '未知' }}</template></el-table-column></el-table>
      <el-button v-if="quickPingRawSelection" link :disabled="quickPingRawLoading" :loading="quickPingRawLoading" data-testid="combined-quick-ping-raw-read" @click="readQuickPingRaw">读取探测 {{ Number(quickPingRawSelection.reference.sequence) + 1 }} 原文</el-button>
      <el-button v-if="quickPingRawSelection" link :disabled="quickPingRawSaving" :loading="quickPingRawSaving"
        data-testid="combined-quick-ping-raw-save" @click="saveQuickPingRaw">保存探测 {{ Number(quickPingRawSelection.reference.sequence) + 1 }} 原文</el-button>
      <p v-if="quickPingRawSaveNotice" role="status">{{ quickPingRawSaveNotice }}</p>
      <p v-if="quickPingRawError" role="alert">所选探针原文核验失败。</p>
      <template v-if="quickPingRawPreview">
        <p>已核证 {{ quickPingRawPreview.bytes }} 字节 · UTF-8 预览</p>
        <pre class="history-raw-preview" data-testid="combined-quick-ping-raw-preview">{{ quickPingRawPreview.text }}</pre>
      </template>
    </section>
  </section>
</template>

<style scoped>
.history-raw-preview { max-height: 16rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.playback-workspace{display:flex;flex-direction:column;gap:14px;min-width:0}.playback-heading{display:flex;justify-content:space-between;align-items:center}.playback-heading h2{margin:0;font-size:16px}.playback-toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:10px}.playback-toolbar :deep(.el-select){width:210px}.playback-toolbar :deep(.el-input){max-width:210px}.playback-boundary{margin:0;color:var(--el-text-color-secondary);font-size:13px}.track,.playback-results{border:1px solid var(--el-border-color-light);border-radius:8px;padding:12px;min-width:0}.track h3{margin:0 0 10px;font-size:14px}.timeline-controls{display:flex;align-items:center;gap:10px;margin-top:12px}
</style>
