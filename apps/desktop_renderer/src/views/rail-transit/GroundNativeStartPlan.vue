<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiErrorDetail } from '../../api/client'
import { ElButton, ElCheckbox, ElInput, ElOption, ElSelect, ElTag, ElMessageBox } from 'element-plus'
import GroundNativeBatchTargets from './GroundNativeBatchTargets.vue'
import { getIntegerCatalogDevice, integerQuickPingIdText, listIntegerCatalogDevices } from '../../api/v2IntegerCatalog'
import type { IntegerCatalogDevice, IntegerCatalogDeviceDetail, IntegerWireId } from '../../api/v2IntegerCatalog'
import { getIntegerSyslogConfig } from '../../api/v2IntegerSyslog'
import type { IntegerSyslogSavedListener } from '../../api/v2IntegerSyslog'
import { startIntegerUnattended, getIntegerSavedUnattendedPlan, saveIntegerUnattendedPlan,
  matchesIntegerSavedUnattendedPlan, validIntegerUnattendedAcMeshTargets, validIntegerUnattendedOpticalTargets } from '../../api/v2IntegerUnattended'
import type { IntegerUnattendedScope, IntegerUnattendedStartResult, IntegerSavedUnattendedPlan, IntegerSavedUnattendedPlanResponse,
  IntegerSavedPlanReviewedTarget, IntegerUnattendedAcTarget, IntegerUnattendedSwitchTarget,
  IntegerReviewedSwitchTarget, IntegerUnattendedOpticalTarget, IntegerUnattendedMrRadioTarget } from '../../api/v2IntegerUnattended'

const props = defineProps<{ scope?: IntegerUnattendedScope; available: boolean; acResourceAvailable?: boolean;
  switchLldpAvailable?: boolean; switchPortsAvailable?: boolean; fitApOpticalAvailable?: boolean;
  acMeshAvailable?: boolean }>()
const emit = defineEmits<{ pending: [value: boolean]; changed: []; saved: [] }>()
type Address = {id: string; role: 'PRIMARY' | 'BACKUP'; address: string}
type Selected = {device_id: string; address_id: string; label: string; unavailable?:boolean}
const open = ref(false), loading = ref(false), addressLoading = ref(false), listenerLoading = ref(false), starting = ref(false)
const search = ref(''), devices = ref<IntegerCatalogDevice[]>([]), next = ref<IntegerWireId | null>(null)
const deviceId = ref(''), addresses = ref<Address[]>([]), addressId = ref('')
const pingTargets = ref<Selected[]>([]), heartbeatTargets = ref<Selected[]>([])
const meshTargets=ref<Selected[]>([])
const mrRadio = ref<1 | 2 | 3>(1)
const mrRadioTargets = ref<Array<Selected & IntegerUnattendedMrRadioTarget>>([])
const acTargets=ref<Array<Selected & IntegerUnattendedAcTarget>>([])
const switchTargets=ref<Array<Selected & IntegerReviewedSwitchTarget>>([])
const opticalTargets = ref<Array<Selected & IntegerUnattendedOpticalTarget>>([])
const acMeshTargets = ref<Array<Selected & IntegerUnattendedAcTarget>>([])
const exactEndpointDevice = ref('')
const opticalAc = ref<{ apId: string; id: string; name: string; addresses: Address[] }>()
const opticalSelectionError = ref('')
const switchOperations = {
  SWITCH_LLDP: '交换机 LLDP',
  SWITCH_PORT_INVENTORY: '交换机端口库存',
} satisfies Record<IntegerUnattendedSwitchTarget['operation'], string>
const useSyslog = ref(false), listener = ref<IntegerSyslogSavedListener>(), error = ref(''), message = ref('')
const catalogError = ref(''), listenerError = ref('')
const result = ref<IntegerUnattendedStartResult['start_results']>([])
const savedPlan=ref<IntegerSavedUnattendedPlanResponse>(),planEnabled=ref(false),planLoading=ref(false),planSaving=ref(false)
const planNotice=ref(''),planError=ref('')
const reviewRequired = ref(false)
const repeat = ref(true), periodSeconds = ref(5)
const residentSelected = computed(() => opticalTargets.value.length > 0 || acMeshTargets.value.length > 0 || mrRadioTargets.value.length > 0)
const cycleRequired = computed(() => residentSelected.value || meshTargets.value.length > 0
  || acTargets.value.length > 0 || switchTargets.value.length > 0)
const finiteSelected = computed(() => cycleRequired.value || pingTargets.value.length > 0 || heartbeatTargets.value.length > 0)
const minimumPeriod = computed(() => meshTargets.value.length || acMeshTargets.value.length ? 5 : 1)
const validPeriod = computed(() => Number.isInteger(periodSeconds.value) && periodSeconds.value >= minimumPeriod.value && periodSeconds.value <= 3600)
let catalogRequest: AbortController | undefined, listenerRequest: AbortController | undefined, addressRequest: AbortController | undefined, startRequest: AbortController | undefined, planRequest:AbortController|undefined
const scopeKey = computed(() => props.scope ? String(props.scope.siteId)+'/'+props.scope.launchId : '')
const selectedDevice = computed(() => {
  const matching = devices.value.filter(row => integerQuickPingIdText(row.device_id) === deviceId.value)
  return matching.length === 1 ? matching[0] : undefined
})
const selectedAddress = computed(() => addresses.value.find(row => row.id === addressId.value))
const selected = computed<Selected | undefined>(() => {
  const device = selectedDevice.value
  const address = selectedAddress.value
  return device && address ? {device_id:deviceId.value,address_id:address.id,label:device.name+' · '+(address.role === 'PRIMARY' ? '主' : '备')+' '+address.address} : undefined
})
const heartbeatContains = computed(() => !!selected.value && heartbeatTargets.value.some(row=>row.device_id===selected.value!.device_id && row.address_id===selected.value!.address_id))
const pingContains = computed(() => !!selected.value && pingTargets.value.some(row => row.device_id===selected.value!.device_id && row.address_id===selected.value!.address_id))
const canAddAc = computed(() => props.acResourceAvailable && selectedDevice.value?.kind === 'ac' && !!selected.value
  && acTargets.value.length < 64 && !acTargets.value.some(row=>row.device_id===selected.value?.device_id))
function switchOperationAvailable(operation: IntegerUnattendedSwitchTarget['operation']) {
  return operation === 'SWITCH_LLDP' ? props.switchLldpAvailable === true : props.switchPortsAvailable === true
}
function canAddSwitch(operation: IntegerUnattendedSwitchTarget['operation']) {
  const target = selected.value
  const endpoint = selectedAddress.value
  if (!target || !endpoint || selectedDevice.value?.kind !== 'switch' || !switchOperationAvailable(operation)) return false
  const sameDevice = switchTargets.value.filter(row => row.device_id === target.device_id)
  return sameDevice.length
    ? sameDevice.every(row => row.address_id === target.address_id && row.role === endpoint.role
      && row.address === endpoint.address && row.operation !== operation)
    : new Set(switchTargets.value.map(row => row.device_id)).size < 2
}
const exactEndpointReady = computed(() => !addressLoading.value && !!deviceId.value && exactEndpointDevice.value === deviceId.value)
const selectedAcMesh = computed(() => {
  const target = selected.value, endpoint = selectedAddress.value
  if (!props.acMeshAvailable || !exactEndpointReady.value || !target || !endpoint
    || selectedDevice.value?.kind !== 'ac') return undefined
  const candidate = { ...target, role: endpoint.role, address: endpoint.address }
  return validIntegerUnattendedAcMeshTargets([...acMeshTargets.value, candidate].map(acWire)) ? candidate : undefined
})
const selectedOptical = computed(() => {
  const target = selected.value, endpoint = selectedAddress.value, ac = opticalAc.value
  if (!props.fitApOpticalAvailable || !exactEndpointReady.value || !target || !endpoint
    || selectedDevice.value?.kind !== 'fit_ap' || ac?.apId !== target.device_id) return undefined
  const acEndpoint = ac.addresses.find(address => address.role === endpoint.role)
  if (!acEndpoint) return undefined
  const candidate = { ...target, role: endpoint.role, address: endpoint.address,
    ac_id: ac.id, ac_address_id: acEndpoint.id, ac_address: acEndpoint.address,
    label: target.label + ' · ' + ac.name + ' ' + acEndpoint.address }
  return validIntegerUnattendedOpticalTargets([...opticalTargets.value, candidate].map(opticalWire)) ? candidate : undefined
})
const unavailableTargets=computed(()=>[...pingTargets.value,...heartbeatTargets.value,...meshTargets.value,...acTargets.value,
  ...switchTargets.value,...opticalTargets.value,...acMeshTargets.value].filter(row=>row.unavailable).length)
const canSubmit = computed(() => props.available && !starting.value && !planSaving.value && !reviewRequired.value && !unavailableTargets.value
  && !selectionConflicts.value.length
  && (finiteSelected.value || useSyslog.value) && (!finiteSelected.value || !loading.value && !addressLoading.value)
  && (!useSyslog.value || !!listener.value && !listenerLoading.value)
  && (!acTargets.value.length || props.acResourceAvailable)
  && switchTargets.value.every(row => switchOperationAvailable(row.operation))
  && (!opticalTargets.value.length || props.fitApOpticalAvailable) && (!acMeshTargets.value.length || props.acMeshAvailable)
  && (!cycleRequired.value || repeat.value)
  && (!finiteSelected.value || !repeat.value || validPeriod.value))
const needsSavedPlan = computed(() => residentSelected.value
  && !matchesIntegerSavedUnattendedPlan(savedPlan.value?.plan ?? null, draftPlan.value))
const canStart = computed(() => canSubmit.value && !needsSavedPlan.value && !(residentSelected.value && planLoading.value))
function matches(scope: IntegerUnattendedScope, response: {site_id:IntegerWireId;launch_id:string}) {
  return String(scope.siteId) === String(response.site_id) && scope.launchId === response.launch_id
    && scopeKey.value===String(scope.siteId)+'/'+scope.launchId
}
async function loadDevices(append=false) {
  const scope=props.scope
  if (!scope) return
  catalogRequest?.abort()
  const request=catalogRequest=new AbortController()
  loading.value=true;catalogError.value=''
  if (!append) { devices.value=[]; next.value=null; deviceId.value=''; addresses.value=[]; addressId.value='' }
  try {
    const page=await listIntegerCatalogDevices(String(scope.siteId),{limit:100,afterId:append ? next.value ?? undefined : undefined,
      search:search.value.trim() ? {field:'name',value:search.value.trim()} : undefined,signal:request.signal})
    if (request!==catalogRequest || !matches(scope,page)) return
    if (!Array.isArray(page.items) || page.items.some(row=>integerQuickPingIdText(row.device_id)===null)) throw new Error('设备目录不可用')
    devices.value=[...(append ? devices.value : []),...page.items.filter(row=>!row.retired)]
    next.value=page.has_more ? page.next_cursor : null
  } catch { if (request===catalogRequest && !request.signal.aborted) catalogError.value='设备目录读取失败，可刷新设备或单独使用已核实的 Syslog 配置。' }
  finally { if (request===catalogRequest) { loading.value=false;catalogRequest=undefined } }
}
async function loadListener() {
  const scope=props.scope
  if(!scope)return
  listenerRequest?.abort()
  const request=listenerRequest=new AbortController()
  listenerLoading.value=true;listenerError.value='';listener.value=undefined
  try {
    const saved=await getIntegerSyslogConfig(String(scope.siteId),scope.launchId,request.signal)
    if (request!==listenerRequest || !matches(scope,saved)) return
    const config=saved.saved_listener
    if (!config || !/^[a-f0-9]{64}$/.test(config.revision) || typeof config.address!=='string'
      || !Number.isInteger(config.port) || config.port<1 || config.port>65535
      || typeof config.tcp_enabled!=='boolean' || typeof config.udp_enabled!=='boolean'
      || !(config.tcp_enabled || config.udp_enabled)) throw new Error('监听配置不可用')
    listener.value=config
  } catch { if (request===listenerRequest && !request.signal.aborted) listenerError.value='Syslog 配置未能读取，可刷新监听配置或单独选择已核实的设备采集。' }
  finally { if (request===listenerRequest) { listenerLoading.value=false;listenerRequest=undefined } }
}
function addressRows(detail: IntegerCatalogDeviceDetail): Address[] {
  return detail.addresses.items.flatMap(item => {
    const id = integerQuickPingIdText(item.address_id)
    return id && (item.role === 'PRIMARY' || item.role === 'BACKUP') && typeof item.address === 'string' && item.address
      ? [{ id, role: item.role, address: item.address }] : []
  })
}
function reviewedEndpoints(detail: IntegerCatalogDeviceDetail, rows: Address[]) {
  return detail.addresses.has_more === false && detail.addresses.next_cursor === null && rows.length > 0
    && rows.length === detail.addresses.items.length && new Set(rows.map(row => row.id)).size === rows.length
    && new Set(rows.map(row => row.role)).size === rows.length
}
watch([deviceId, () => props.fitApOpticalAvailable], async ([value])=>{
  addressRequest?.abort(); addresses.value=[];addressId.value='';addressLoading.value=false
  exactEndpointDevice.value='';opticalAc.value=undefined;opticalSelectionError.value=''
  const scope=props.scope
  if (!value || !scope) return
  const request=addressRequest=new AbortController()
  addressLoading.value=true
  try {
    const detail=await getIntegerCatalogDevice(String(scope.siteId),value,{signal:request.signal})
    if (request!==addressRequest || !matches(scope,detail) || deviceId.value!==value) return
    if (integerQuickPingIdText(detail.device.device_id)!==value || detail.device.retired || !Array.isArray(detail.addresses.items)) throw new Error('设备地址未确认')
    addresses.value=addressRows(detail)
    if (addresses.value.length===1) addressId.value=addresses.value[0]!.id
    if (detail.addresses.has_more) error.value='地址列表仅显示首批，未显示的地址请在对应采集页面选择。'
    if (detail.device.kind === selectedDevice.value?.kind && reviewedEndpoints(detail, addresses.value)) exactEndpointDevice.value=value
    if (props.fitApOpticalAvailable && detail.device.kind === 'fit_ap') {
      const acId = integerQuickPingIdText(detail.controller_id)
      opticalSelectionError.value='当前 FIT-AP 的 AC 归属或同角色管理地址未核实。'
      if (!acId || acId === value || exactEndpointDevice.value !== value) return
      const ac = await getIntegerCatalogDevice(String(scope.siteId), acId, { signal: request.signal })
      if (request !== addressRequest || deviceId.value !== value || !matches(scope, ac)) return
      if (integerQuickPingIdText(ac.device.device_id) !== acId || ac.device.kind !== 'ac' || ac.device.retired
        || typeof ac.device.name !== 'string' || !ac.device.name || !Array.isArray(ac.addresses.items)) return
      const endpoints = addressRows(ac)
      if (!reviewedEndpoints(ac, endpoints)) return
      opticalAc.value={apId:value,id:acId,name:ac.device.name,addresses:endpoints}
      opticalSelectionError.value=''
    }
  } catch {
    if (request === addressRequest && !request.signal.aborted && !opticalSelectionError.value) error.value='当前设备管理地址读取失败。'
  }
  finally {if(request===addressRequest){addressLoading.value=false;addressRequest=undefined}}
})
function reset() {
  catalogRequest?.abort();listenerRequest?.abort();addressRequest?.abort();startRequest?.abort();planRequest?.abort()
  catalogRequest=undefined;listenerRequest=undefined;addressRequest=undefined;startRequest=undefined;planRequest=undefined
  savedPlan.value=undefined;planEnabled.value=false;planLoading.value=false;planSaving.value=false;planNotice.value='';planError.value=''
  devices.value=[];next.value=null;deviceId.value='';addressId.value='';addresses.value=[]
  pingTargets.value=[];heartbeatTargets.value=[];meshTargets.value=[];acTargets.value=[];switchTargets.value=[];listener.value=undefined;useSyslog.value=false
  opticalTargets.value=[];acMeshTargets.value=[];mrRadioTargets.value=[];mrRadio.value=1;exactEndpointDevice.value='';opticalAc.value=undefined;opticalSelectionError.value=''
  result.value=[];error.value='';catalogError.value='';listenerError.value='';message.value='';open.value=false;loading.value=false;listenerLoading.value=false;addressLoading.value=false;reviewRequired.value=false;repeat.value=true;periodSeconds.value=5
  starting.value=false;emit('pending',false)
}
watch(scopeKey,reset)
onBeforeUnmount(reset)
function addPing() {
  if (selected.value && !pingContains.value && pingTargets.value.length<64) pingTargets.value.push({...selected.value})
}
function addHeartbeat() { if(selected.value && !heartbeatContains.value && heartbeatTargets.value.length<64) heartbeatTargets.value.push({...selected.value}) }
const canAddMesh = computed(() => selectedDevice.value?.kind === 'mr' && !!selected.value
  && meshTargets.value.length < 2 && !meshTargets.value.some(row => row.device_id === selected.value?.device_id))
const canAddMrRadio = computed(() => selectedDevice.value?.kind === 'mr' && !!selected.value
  && mrRadioTargets.value.length === 0)
function addMesh() {
  if (!canAddMesh.value || !selected.value) return
  meshTargets.value.push({...selected.value})
  repeat.value = true
}
function addMrRadio() {
  if (!canAddMrRadio.value || !selected.value || !selectedAddress.value) return
  mrRadioTargets.value.push({ ...selected.value, role: selectedAddress.value.role, address: selectedAddress.value.address, radio: mrRadio.value })
  repeat.value = true
}
function addAc(){
  const target=selected.value, endpoint=selectedAddress.value
  if(!canAddAc.value || !target || !endpoint)return
  acTargets.value.push({...target,role:endpoint.role,address:endpoint.address})
  repeat.value=true
}
function addSwitch(operation: IntegerUnattendedSwitchTarget['operation']) {
  const target = selected.value, endpoint = selectedAddress.value
  if (!target || !endpoint || !canAddSwitch(operation)) return
  switchTargets.value.push({...target, operation, role:endpoint.role, address:endpoint.address})
  repeat.value = true
}
function addOptical() {
  if (!selectedOptical.value) return
  opticalTargets.value.push(selectedOptical.value)
  repeat.value = true
}
function addAcMesh() {
  if (!selectedAcMesh.value) return
  acMeshTargets.value.push(selectedAcMesh.value)
  repeat.value = true
}
function addBatch(operation:'quick_ping'|'heartbeat'|'both',items:Selected[]){
  if(starting.value||!props.available)return
  const merge=(current:Selected[])=>{
    const keys=new Set(current.map(wireKey))
    return [...current,...items.filter(item=>!keys.has(wireKey(item)))]
  }
  const ping=operation==='quick_ping'||operation==='both'?merge(pingTargets.value):pingTargets.value
  const heartbeat=operation==='heartbeat'||operation==='both'?merge(heartbeatTargets.value):heartbeatTargets.value
  if(ping.length>64||heartbeat.length>64){error.value='超过每项业务64地址上限，未加入任何批量目标。';return}
  pingTargets.value=ping;heartbeatTargets.value=heartbeat
}
function wireKey(target:Selected){return target.device_id+'/'+target.address_id}
function wire(target: Selected) { return {device_id:target.device_id,address_id:target.address_id} }
function acWire(target: IntegerUnattendedAcTarget): IntegerUnattendedAcTarget {
  const { device_id, address_id, role, address } = target
  return { device_id, address_id, role, address }
}
function opticalWire(target: IntegerUnattendedOpticalTarget): IntegerUnattendedOpticalTarget {
  const { ac_id, ac_address_id, ac_address } = target
  return { ...acWire(target), ac_id, ac_address_id, ac_address }
}
function switchWire(target: Selected & IntegerReviewedSwitchTarget): IntegerReviewedSwitchTarget {
  return {...wire(target), operation:target.operation, role:target.role, address:target.address}
}
const draftPlan = computed<IntegerSavedUnattendedPlan>(() => ({
  quick_ping_targets: pingTargets.value.map(wire), heartbeat_targets: heartbeatTargets.value.map(wire),
  mr_mesh_targets: meshTargets.value.map(wire),
  ...(mrRadioTargets.value.length ? {mr_radio_targets: mrRadioTargets.value.map(row => ({device_id:row.device_id,address_id:row.address_id,role:row.role,address:row.address,radio:row.radio}))} : {}),
  ...(acTargets.value.length ? {ac_resource_targets: acTargets.value.map(acWire)} : {}),
  ...(switchTargets.value.length ? {switch_targets: switchTargets.value.map(switchWire)} : {}),
  ...(opticalTargets.value.length ? {fit_ap_optical_targets: opticalTargets.value.map(opticalWire)} : {}),
  ...(acMeshTargets.value.length ? {ac_mesh_targets: acMeshTargets.value.map(acWire)} : {}),
  syslog: useSyslog.value, period_seconds: finiteSelected.value && repeat.value ? periodSeconds.value : null,
}))
async function start() {
  const scope=props.scope
  if (!scope || !canStart.value) return
  const request=startRequest=new AbortController()
  starting.value=true;reviewRequired.value=true;emit('pending',true);result.value=[];error.value='';message.value='正在提交所选采集业务。'
  try {
    const { period_seconds, ...sources } = draftPlan.value
    const response=await startIntegerUnattended(scope,{...sources,
      syslog_revision:useSyslog.value ? listener.value!.revision:null,
      ...(period_seconds === null ? {} : {period_seconds})},request.signal)
    if(startRequest!==request || !matches(scope,response)) return
    result.value=response.start_results
    message.value='已收到各业务结果；请以统一状态及实际持久化结果为准。'
  } catch (cause) {
    if(startRequest===request && !request.signal.aborted) {
      const detail = apiErrorDetail(cause)
      error.value = startErrorLabel(detail)
      message.value=''
    }
  } finally {
    if(startRequest===request){startRequest=undefined;starting.value=false;emit('pending',false);emit('changed')}
  }
}
async function readPlanInfo(){
  const scope=props.scope
  if(!scope||planSaving.value)return
  planRequest?.abort()
  const request=planRequest=new AbortController()
  planLoading.value=true;planError.value=''
  try{
    const saved=await getIntegerSavedUnattendedPlan(scope,request.signal)
    if(request!==planRequest||!matches(scope,saved))return
    savedPlan.value=saved;planEnabled.value=true
  }catch(cause){
    if(request===planRequest&&!request.signal.aborted){
      // An older/native backend without the verified persistent capability
      // cannot expose a working Save. Keep ordinary collection independent.
      if(planEnabled.value||apiErrorDetail(cause).status!==404)planError.value='已保存方案暂不可核实，请刷新后再保存。'
      savedPlan.value=undefined
    }
  }finally{if(request===planRequest){planRequest=undefined;planLoading.value=false}}
}
function selectedFromReview(row:IntegerSavedPlanReviewedTarget):Selected{
  const label=row.device_name||'待核实设备'
  const endpoint=row.role&&row.address ? ' · '+(row.role==='PRIMARY'?'主 ':'备 ')+row.address : ''
  if(row.state==='UNAVAILABLE')return {device_id:String(row.device_id),address_id:String(row.address_id),label:label+endpoint+' · 地址未核实',unavailable:true}
  return {device_id:String(row.device_id),address_id:String(row.address_id),label:label+endpoint}
}
async function loadSavedPlan(){
  if(!props.available||starting.value||planSaving.value||planLoading.value)return
  // Read fresh Static relationships on every explicit load; never use an old
  // returned address as collection authority, or start automatically.
  const scope=props.scope
  await readPlanInfo()
  if(!scope||!savedPlan.value||!matches(scope,savedPlan.value)||!props.available||starting.value||planSaving.value)return
  const plan=savedPlan.value.plan
  if(!plan)return
  pingTargets.value=plan.quick_ping_targets.map(selectedFromReview)
  heartbeatTargets.value=plan.heartbeat_targets.map(selectedFromReview)
  meshTargets.value=(plan.mr_mesh_targets??[]).map(selectedFromReview)
  acTargets.value=(plan.ac_resource_targets??[]).map(row=>({...selectedFromReview(row),role:row.role,address:row.address}))
  switchTargets.value=(plan.switch_targets??[]).map(row=>({
    ...selectedFromReview(row), operation:row.operation, role:row.role, address:row.address,
  }))
  opticalTargets.value = (plan.fit_ap_optical_targets ?? []).map(row => {
    const selected = selectedFromReview(row)
    return { ...opticalWire(row), ...selected, label: selected.label + ' · ' + (row.ac_name || 'AC ' + row.ac_id) + ' ' + row.ac_address }
  })
  acMeshTargets.value = (plan.ac_mesh_targets ?? []).map(row => ({ ...selectedFromReview(row), role: row.role, address: row.address }))
  mrRadioTargets.value = (plan.mr_radio_targets ?? []).map(row => ({
    ...selectedFromReview(row), role: row.role, address: row.address, radio: row.radio,
  }))
  useSyslog.value=plan.syslog;repeat.value=plan.period_seconds!==null
  periodSeconds.value=plan.period_seconds??5
  reviewRequired.value=false;result.value=[];message.value=''
  planNotice.value=unavailableTargets.value
    ?'方案已读取；存在 '+unavailableTargets.value+' 个未核实目标，请移除后重新选择。'
    :'已读取保存方案；请检查当前选择并手动启动。'
  if(plan.syslog)void loadListener()
}
const canSavePlan=computed(()=>planEnabled.value&&!!savedPlan.value&&!planLoading.value&&!planSaving.value
  &&canSubmit.value)
async function savePlan(){
  const scope=props.scope,previous=savedPlan.value
  if(!scope||!previous||!canSavePlan.value)return
  if(!previous.schema_ready){
    planSaving.value=true
    try{
      await ElMessageBox.confirm('本局点首次保存方案将执行受控 Static 配置扩展并保留独立备份；需停止相关采集。软件不会自动停止或启动采集。继续保存？','首次保存采集方案',{type:'warning',confirmButtonText:'确认保存',cancelButtonText:'取消'})
    }catch{return}
    finally{if(savedPlan.value === previous)planSaving.value=false}
    if(savedPlan.value !== previous || !canSavePlan.value)return
  }
  const plan = draftPlan.value
  const syslogRevision=useSyslog.value?listener.value!.revision:null
  planRequest?.abort()
  const request=planRequest=new AbortController()
  planSaving.value=true;planNotice.value='';planError.value=''
  try{
    const saved=await saveIntegerUnattendedPlan(scope,plan,previous.revision,syslogRevision,request.signal)
    if(request!==planRequest||!matches(scope,saved))return
    savedPlan.value=saved;planNotice.value='采集方案已保存并确认回读；不会自动启动。'
    emit('saved')
  }catch(cause){
    if(request===planRequest&&!request.signal.aborted){
      savedPlan.value=undefined;planError.value=apiErrorDetail(cause).status===409 ? '当前计划或采集状态已变化；确认停止相关采集后刷新已保存方案再保存。' : '采集方案保存未确认；请刷新已保存方案，勿直接重复覆盖。'
    }
  }finally{if(request===planRequest){planRequest=undefined;planSaving.value=false}}
}
function refreshSources(){void loadDevices();void loadListener();void readPlanInfo()}
function showConfiguration() { open.value=!open.value;if(open.value) refreshSources() }
function newSelection(){pingTargets.value=[];heartbeatTargets.value=[];meshTargets.value=[];mrRadioTargets.value=[];mrRadio.value=1;acTargets.value=[];switchTargets.value=[];opticalTargets.value=[];acMeshTargets.value=[];useSyslog.value=false;result.value=[];message.value='';reviewRequired.value=false;refreshSources()}
const sourceNames={quick_ping:'快速 Ping',heartbeat:'Heartbeat',mr_mesh_link:'MR Mesh',ac_fit_ap_resources:'AC 资源',switch_collection:'交换机采集',
  fit_ap_optical:'轨旁 FIT-AP 光衰',ac_mesh_link:'AC Mesh-Link',mr_radio_statistics:'MR 射频统计',syslog:'Syslog',resident_plan:'常驻采集方案'}
const selectionConflicts = computed(() => {
  const targets = {
    fit_ap_optical: opticalTargets.value.map(row => row.device_id),
    opticalControllers: opticalTargets.value.map(row => row.ac_id),
    ac_fit_ap_resources: acTargets.value.map(row => row.device_id),
    ac_mesh_link: acMeshTargets.value.map(row => row.device_id),
    mr_mesh_link: meshTargets.value.map(row => row.device_id),
    quick_ping: pingTargets.value.map(row => row.device_id),
    heartbeat: heartbeatTargets.value.map(row => row.device_id),
    switch_collection: switchTargets.value.map(row => row.device_id),
  }
  const conflicts: string[] = []
  const sharedSources = ['quick_ping', 'heartbeat', 'switch_collection', 'ac_fit_ap_resources', 'fit_ap_optical', 'opticalControllers'] as const
  const competingSources = {
    mr_mesh_link: [...sharedSources, 'ac_mesh_link'],
    ac_mesh_link: sharedSources,
    ac_fit_ap_resources: ['opticalControllers'],
  } as const
  for (const first of ['mr_mesh_link', 'ac_mesh_link', 'ac_fit_ap_resources'] as const) {
    for (const second of competingSources[first]) {
      const shared = [...new Set(targets[first].filter(id => targets[second].includes(id)))]
      if (shared.length) {
        const secondSource = second === 'opticalControllers' ? '轨旁 FIT-AP 光衰前置 AC' : sourceNames[second]
        conflicts.push(`${sourceNames[first]} 与 ${secondSource} 共用设备 ${shared.join('、')}`)
      }
    }
  }
  return conflicts
})

function startErrorLabel(detail: ReturnType<typeof apiErrorDetail>): string {
  if (detail.originalMessage === 'save and review the exact resident capture plan before starting')
    return '已保存方案与本次选择不一致，请刷新并重新核对。'
  if (detail.originalMessage === 'unattended plan selects a device shared by competing collection owners')
    return '后端发现所选来源共用设备，请重新核对设备及其当前归属。'
  if (detail.status === 403 || detail.status === 409)
    return '后端拒绝本次启动，请核对所选来源、已保存方案和当前采集状态。'
  return '本次启动未确认；请先查看统一状态，不要重复提交。'
}

const resultNames={ACCEPTED:'已受理（以实际状态为准）',PARTIAL:'部分启动或完成',CANCELLED:'已取消',NOT_STARTED:'未启动',UNCONFIRMED:'未确认，请核对状态',QUEUED:'已提交续轮，等候实际采集',RETAINED:'保留正在运行的原采集任务（未重新监听）',RETAINED_PARTIAL:'保留部分可用的原采集任务（未重新监听）'}
</script>

<template>
  <div class="ground-plan">
    <el-button :disabled="!available || starting" @click="showConfiguration">统一采集配置</el-button>
    <section v-if="open" aria-label="统一采集配置">
      <div class="ground-plan-row">
        <el-input v-model="search" placeholder="按设备名称搜索" :disabled="starting" @keyup.enter="loadDevices()" />
        <el-button :disabled="starting || loading" @click="loadDevices()">搜索 / 刷新</el-button>
        <el-select v-model="deviceId" filterable placeholder="选择设备" :disabled="starting || loading" data-testid="ground-plan-devices">
          <el-option v-for="device in devices" :key="String(device.device_id)" :label="device.name" :value="integerQuickPingIdText(device.device_id) ?? ''" />
        </el-select>
        <el-button v-if="next !== null" :disabled="starting || loading" @click="loadDevices(true)">更多设备</el-button>
        <el-select v-model="addressId" placeholder="选择主管理或备用地址" :disabled="starting || addressLoading" data-testid="ground-plan-addresses">
          <el-option v-for="address in addresses" :key="address.id" :label="(address.role==='PRIMARY'?'主 ':'备 ')+address.address" :value="address.id"/>
        </el-select>
        <el-button :disabled="starting || !selected || pingContains || pingTargets.length>=64" @click="addPing">加入快速 Ping</el-button>
        <el-button :disabled="starting || !selected || heartbeatContains || heartbeatTargets.length>=64" @click="addHeartbeat">加入 Heartbeat</el-button>
      </div>
      <p v-if="catalogError" role="alert">{{catalogError}}</p>
      <GroundNativeBatchTargets :scope="scope" :disabled="starting||!available||reviewRequired" :ping="pingTargets" :heartbeat="heartbeatTargets" @add="addBatch"/>
      <div class="ground-plan-row"><strong>快速 Ping（{{pingTargets.length}}/64）</strong>
        <el-tag v-for="(target,index) in pingTargets" :key="target.device_id+'/'+target.address_id" :closable="!starting" @close="pingTargets.splice(index,1)">{{target.label}}</el-tag>
      </div>
      <div class="ground-plan-row"><strong>Heartbeat（{{heartbeatTargets.length}}/64）</strong>
        <el-tag v-for="(target,index) in heartbeatTargets" :key="target.device_id+'/'+target.address_id" :closable="!starting" @close="heartbeatTargets.splice(index,1)">{{target.label}}</el-tag>
        <span>Heartbeat 不同设备在共享预算内并行，同设备主备依次，快速 Ping 与多地址 Heartbeat 分批执行。</span>
      </div>
      <div class="ground-plan-row">
        <el-button :disabled="starting || !canAddMesh" @click="addMesh">加入 MR Mesh</el-button>
        <el-tag v-for="(target,index) in meshTargets" :key="target.device_id+'/'+target.address_id" :closable="!starting" @close="meshTargets.splice(index,1)">{{target.label}}</el-tag>
        <span v-if="meshTargets.length">MR Mesh 每轮串行采集，最短间隔 5 秒。</span>
      </div>
      <div class="ground-plan-row">
        <el-select v-model="mrRadio" placeholder="选择 MR Radio" :disabled="starting || !selected || selectedDevice?.kind !== 'mr'">
          <el-option v-for="radio in [1,2,3]" :key="radio" :label="'Radio '+radio" :value="radio" />
        </el-select>
        <el-button :disabled="starting || !canAddMrRadio" data-testid="ground-plan-add-mr-radio" @click="addMrRadio">加入 MR 射频统计</el-button>
        <el-tag v-for="(target,index) in mrRadioTargets" :key="target.device_id+'/'+target.address_id+'/'+target.radio" :closable="!starting"
          @close="mrRadioTargets.splice(index,1)">{{target.label}} · Radio {{target.radio}}</el-tag>
        <span v-if="mrRadioTargets.length">MR 射频统计独立周期运行，最短间隔 5 秒。</span>
      </div>
      <div v-if="acResourceAvailable || acTargets.length" class="ground-plan-row">
        <el-button :disabled="starting || !canAddAc" data-testid="ground-plan-add-ac" @click="addAc">加入 AC 资源</el-button>
        <el-tag v-for="(target,index) in acTargets" :key="target.device_id" :closable="!starting" @close="acTargets.splice(index,1)">{{target.label}}</el-tag>
      </div>
      <div v-if="switchLldpAvailable || switchPortsAvailable || switchTargets.length" class="ground-plan-row">
        <template v-for="(label, operation) in switchOperations" :key="operation">
          <el-button v-if="switchOperationAvailable(operation)" :disabled="starting || !canAddSwitch(operation)"
            @click="addSwitch(operation)">加入{{label}}</el-button>
        </template>
        <el-tag v-for="(target,index) in switchTargets" :key="target.device_id+'/'+target.operation" :closable="!starting"
          @close="switchTargets.splice(index,1)">{{target.label}} · {{switchOperations[target.operation]}}</el-tag>
      </div>
      <div v-if="fitApOpticalAvailable || opticalTargets.length" class="ground-plan-row">
        <el-button v-if="fitApOpticalAvailable" :disabled="starting || !selectedOptical" data-testid="ground-plan-add-optical"
          @click="addOptical">加入轨旁 FIT-AP 光衰</el-button>
        <el-tag v-for="(target,index) in opticalTargets" :key="target.device_id" :closable="!starting"
          @close="opticalTargets.splice(index,1)">{{target.label}}</el-tag>
        <span v-if="!addressLoading && selectedDevice?.kind==='fit_ap' && opticalSelectionError" role="status">{{opticalSelectionError}}</span>
        <span v-else-if="!addressLoading && selectedAddress && opticalAc && !opticalAc.addresses.some(row=>row.role===selectedAddress?.role)"
          role="status">所属 AC 缺少同角色管理地址。</span>
      </div>
      <div v-if="acMeshAvailable || acMeshTargets.length" class="ground-plan-row">
        <el-button v-if="acMeshAvailable" :disabled="starting || !selectedAcMesh" data-testid="ground-plan-add-ac-mesh"
          @click="addAcMesh">加入 AC Mesh-Link</el-button>
        <el-tag v-for="(target,index) in acMeshTargets" :key="target.device_id" :closable="!starting"
          @close="acMeshTargets.splice(index,1)">{{target.label}}</el-tag>
        <span v-if="!addressLoading && selectedDevice?.kind==='ac' && exactEndpointDevice!==deviceId"
          role="status">当前 AC 管理地址未能唯一核实。</span>
      </div>
      <div class="ground-plan-row">
        <el-checkbox v-model="useSyslog" :disabled="starting || (!listener && !useSyslog)">同时启动 Syslog</el-checkbox>
        <span v-if="listener">{{listener.address}}:{{listener.port}} · {{[listener.tcp_enabled?'TCP':'',listener.udp_enabled?'UDP':''].filter(Boolean).join(' / ')}}</span>
        <span v-else>{{listenerLoading?'读取监听配置中':'尚未读取已保存的监听配置'}}</span>
        <el-button :disabled="starting || listenerLoading" @click="loadListener">刷新监听配置</el-button>
      </div>
      <p v-if="listenerError" role="alert">{{listenerError}}</p>
      <div v-if="finiteSelected" class="ground-plan-row">
        <el-checkbox v-model="repeat" :disabled="starting || cycleRequired">持续监测</el-checkbox>
        <label v-if="repeat">每轮结束后等待 <input v-model.number="periodSeconds" type="number" :min="minimumPeriod" max="3600" step="1" :disabled="starting" data-testid="ground-plan-period"/> 秒</label>
        <span>每轮执行独立的真实任务，等待上轮排空后才继续，不积压补跑。</span>
      </div>
      <p v-for="conflict in selectionConflicts" :key="conflict" role="alert">{{ conflict }}。请移除一个冲突目标。</p>
      <p v-if="unavailableTargets" role="alert">有 {{ unavailableTargets }} 个目标未通过当前局点核实；请移除后重新选择设备和管理地址。</p>
      <p v-if="needsSavedPlan && !starting" role="status">含轨旁 FIT-AP 光衰、AC Mesh-Link 或 MR 射频统计的周期需要先保存并核对当前方案。</p>
      <div v-if="!planEnabled && planError" class="ground-plan-row">
        <p role="alert">{{planError}}</p><el-button :disabled="planLoading || starting" @click="readPlanInfo">重试读取已保存方案</el-button>
      </div>
      <div v-if="planEnabled" class="ground-plan-row" data-testid="ground-saved-plan">
        <el-button :disabled="!available || starting || planLoading || planSaving" @click="readPlanInfo">刷新已保存方案</el-button>
        <el-button :disabled="!available || starting || planLoading || planSaving || !savedPlan?.plan" data-testid="ground-plan-load" @click="loadSavedPlan">读取已保存方案</el-button>
        <el-button :disabled="!canSavePlan" :loading="planSaving" data-testid="ground-plan-save" @click="savePlan">保存当前方案</el-button>
        <span v-if="savedPlan && !savedPlan.plan">当前没有已保存方案。</span>
        <span v-if="savedPlan && !savedPlan.schema_ready">首次保存需要受控配置扩展及备份，不会自动停止采集。</span>
        <span v-if="planNotice" role="status">{{ planNotice }}</span>
        <span v-if="planError" role="alert">{{ planError }}</span>
      </div>
      <el-button type="primary" :loading="starting" :disabled="!canStart" data-testid="ground-plan-start" @click="start">启动所选采集业务</el-button>
      <el-button v-if="reviewRequired && !starting" :disabled="!available" @click="newSelection">重新选择新任务</el-button>
    </section>
    <p v-if="message" role="status">{{message}}</p><p v-if="error" role="alert">{{error}}</p>
    <div v-for="item in result" :key="item.owner">{{sourceNames[item.owner]}} · {{resultNames[item.status]}}</div>
  </div>
</template>

<style scoped>
.ground-plan { display: grid; gap: 6px; }
.ground-plan > section { border:1px solid var(--nc-border);border-radius:6px;padding:8px;display:grid;gap:8px; }
.ground-plan-row { display:flex;flex-wrap:wrap;align-items:center;gap:8px; }
.ground-plan-row :deep(.el-input),.ground-plan-row :deep(.el-select) { width:230px; }
.ground-plan > p { margin:0; }
</style>
