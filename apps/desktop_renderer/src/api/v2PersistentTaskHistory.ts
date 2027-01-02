import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export const taskHistoryOperations = {
  QUICK_PING: 'Quick Ping', HEARTBEAT: 'Heartbeat', SYSLOG: 'Syslog', FIT_AP_OPTICAL: '轨旁 AP 光衰',
  SWITCH_LLDP: '交换机 LLDP', SWITCH_PORT_INVENTORY: '交换机端口', AC_FIT_AP_RESOURCES: 'AC / FIT-AP',
  AC_MESH_LINK: 'AC MESH', MR_MESH_LINK: 'MR MESH', MR_MESH_SWITCH_HISTORY: 'MR 主链路切换记录',
  MR_CHANNEL_BUSY: 'MR 信道繁忙度', MR_RADIO_STATISTICS: 'MR 射频统计', CONFIG_SNAPSHOT: '配置采集',
  DEVICE_DIAGNOSTIC: '设备诊断', CONFIG_SAVE_FORCE: '保存设备配置',
}
export const taskHistoryStates = {
  ADMITTED: '已接纳', DISPATCH_CLAIMED: '已取得执行权', PREPARATION_ABANDONED: '准备已放弃',
  RUNNING: '记录为运行中', COMPLETED: '已完成', RAW_ONLY: '仅原始数据', FAILED: '失败',
  CANCELLED: '已取消', DRAIN_UNCONFIRMED: '排空未确认', UNCONFIRMED: '保存结果未确认',
}
export const taskHistoryTimeKinds = {
  ADMITTED: '任务接纳时间', COMPLETED: '任务完成时间', QUICK_PING_PROBE: 'Quick Ping 原始探测接收时间',
}
export type TaskHistoryTimeKind = keyof typeof taskHistoryTimeKinds
type Operation = keyof typeof taskHistoryOperations
type State = keyof typeof taskHistoryStates
export interface PersistedTaskRow {
  session_id: IntegerWireId; task_id: IntegerWireId; operation: Operation; state: State
  source_id: IntegerWireId | null; generation_id: IntegerWireId | null
  device_id: IntegerWireId | null; address_id: IntegerWireId | null; role: 'PRIMARY' | 'BACKUP' | null
  device_name: string | null; current_address: string | null
  admitted_at_ns: IntegerWireId | null; completed_at_ns: IntegerWireId | null
  outcome: string | null; fact_count: number | null
  raw_receipt_sha256?:string|null
  quick_ping_fact_evidence: 'COMMITTED_HISTORY' | 'UNAVAILABLE' | null
  quick_ping_capture_launch_id?: string | null
  quick_ping_source_id?: IntegerWireId | null
  quick_ping_generation_id?: IntegerWireId | null
  quick_ping_deadline_capture_launch_id?: string
  quick_ping_interrupted_raw?: {
    capture_launch_id: string
    probes: { sequence: number; receipt_sha256: string }[]
  }
  first_probe_received_at: string | null; last_probe_received_at: string | null
}
export type TaskHistoryTarget = {deviceId:IntegerWireId; addressId?:IntegerWireId; role?:'PRIMARY'|'BACKUP'}
interface Result { site_id: string; launch_id: string; items: PersistedTaskRow[]; next_cursor: IntegerWireId | null; unknown_time_count: number }
export async function readPersistedTaskHistory(scope: {siteId: string; launchId: string}, options: {
  operation: Operation | ''; state: State | ''; cursor: IntegerWireId | null; signal: AbortSignal
  time?: {kind:TaskHistoryTimeKind; from:string; before:string}
  target?: TaskHistoryTarget
}): Promise<Result> {
  if (!validIntegerId(scope.siteId) || !/^[a-f0-9]{32}$/.test(scope.launchId)) throw Error('局点范围无效')
  const params = new URLSearchParams({site_id:scope.siteId, requested_launch_id:scope.launchId, limit:'50'})
  if (options.operation) params.set('operation', options.operation)
  if (options.state) params.set('state', options.state)
  if (options.cursor !== null) params.set('before_session_id', String(options.cursor))
  if (options.target) {
    const {deviceId,addressId,role}=options.target
    const switchOperation = options.operation === 'SWITCH_LLDP' || options.operation === 'SWITCH_PORT_INVENTORY'
    if (!integerQuickPingIdText(deviceId) ||
        role !== undefined && (addressId === undefined || !['PRIMARY', 'BACKUP'].includes(role)) ||
        addressId !== undefined && (!integerQuickPingIdText(addressId) || role === undefined && !switchOperation))
      throw Error('设备或地址范围无效')
    params.set('device_id',String(deviceId))
    if (addressId !== undefined) params.set('address_id', String(addressId))
    if (role !== undefined) params.set('role', role)
  }
  if (options.time) {
    const {kind,from,before}=options.time
    if (!Object.hasOwn(taskHistoryTimeKinds,kind) || !Number.isFinite(Date.parse(from)) ||
        !Number.isFinite(Date.parse(before)) || Date.parse(from)>=Date.parse(before)) throw Error('请选择有效的开始和结束时间')
    params.set('time_kind',kind);params.set('from_at',from);params.set('before_at',before)
  }
  const page = await apiRequest<Result>('/api/v2/integer/tasks/history?' + params, {signal:options.signal, coalesce:false})
  options.signal.throwIfAborted()
  if (!page || page.site_id !== scope.siteId || page.launch_id !== scope.launchId || !Array.isArray(page.items) || page.items.length > 50)
    throw Error('历史任务局点或分页无效')
  if (!Number.isInteger(page.unknown_time_count) || page.unknown_time_count < 0 ||
      page.unknown_time_count+page.items.length>50 || !options.time && page.unknown_time_count!==0)
    throw Error('历史任务未知时间统计无效')
  let previous = options.cursor === null ? null : BigInt(options.cursor)
  for (const row of page.items) {
    const id = integerQuickPingIdText(row.session_id)
    if (!id || previous !== null && BigInt(id) >= previous || !integerQuickPingIdText(row.task_id)
      || !Object.hasOwn(taskHistoryOperations,row.operation) || !Object.hasOwn(taskHistoryStates,row.state)
      || options.operation && row.operation !== options.operation || options.state && row.state !== options.state
      || options.target && String(row.device_id) !== String(options.target.deviceId)
      || options.target?.addressId !== undefined && (String(row.address_id) !== String(options.target.addressId) || row.role === null)
      || options.target?.role !== undefined && row.role !== options.target.role
      || row.device_id !== null && !integerQuickPingIdText(row.device_id)
      || row.address_id !== null && !integerQuickPingIdText(row.address_id)
      || row.role !== null && !['PRIMARY','BACKUP'].includes(row.role)
      || row.operation === 'SYSLOG' && (row.source_id !== null || row.generation_id !== null)
      || row.operation !== 'SYSLOG' && (!integerQuickPingIdText(row.source_id) || !integerQuickPingIdText(row.generation_id))
      || row.admitted_at_ns !== null && !integerQuickPingIdText(row.admitted_at_ns)
      || row.completed_at_ns !== null && !integerQuickPingIdText(row.completed_at_ns)
      || row.fact_count !== null && (!Number.isSafeInteger(row.fact_count) || row.fact_count < 0))
      throw Error('历史任务证据无效')
    const unconfirmedSave = row.operation === 'CONFIG_SAVE_FORCE' && row.state === 'UNCONFIRMED' &&
      row.outcome === 'UNCONFIRMED' && row.fact_count === null && row.raw_receipt_sha256 != null &&
      row.device_id !== null && row.address_id !== null && row.role !== null && row.completed_at_ns !== null
    if ((row.state === 'UNCONFIRMED' || row.outcome === 'UNCONFIRMED') && !unconfirmedSave)
      throw Error('保存配置任务的原始尝试证据无效')
    const unconfirmedHeartbeatRaw = row.operation === 'HEARTBEAT' && row.state === 'DRAIN_UNCONFIRMED' &&
      row.outcome === 'DRAIN_UNCONFIRMED' && row.fact_count === null && row.completed_at_ns !== null &&
      row.device_id !== null && row.address_id !== null && row.role !== null
    const interruptedSyslogRaw = row.operation === 'SYSLOG' && row.state === 'DRAIN_UNCONFIRMED' &&
      row.outcome === 'DRAIN_UNCONFIRMED' && row.fact_count !== null && row.fact_count > 0 && row.completed_at_ns !== null &&
      row.device_id === null && row.address_id === null && row.role === null
    if(row.raw_receipt_sha256!=null&&(!/^[a-f0-9]{64}$/.test(row.raw_receipt_sha256)||row.operation==='QUICK_PING'||
      !(unconfirmedSave||unconfirmedHeartbeatRaw||interruptedSyslogRaw||(row.state==='COMPLETED'&&row.outcome==='OBSERVED')||(row.state==='RAW_ONLY'&&row.outcome==='RAW_ONLY')||(row.state==='FAILED'&&row.outcome==='FAILED')||(row.operation!=='SYSLOG'&&row.state==='CANCELLED'&&row.outcome==='CANCELLED'&&row.fact_count===null))))
      throw Error('历史任务原始证据绑定无效')
    if (row.operation === 'QUICK_PING' && row.state === 'COMPLETED') {
      if (row.quick_ping_fact_evidence === 'COMMITTED_HISTORY') {
        if (row.fact_count !== 3 || !row.first_probe_received_at || !row.last_probe_received_at ||
          !integerQuickPingIdText(row.device_id) || !integerQuickPingIdText(row.address_id) ||
          row.role !== 'PRIMARY' && row.role !== 'BACKUP' ||
          !row.quick_ping_capture_launch_id || !/^[a-f0-9]{32}$/.test(row.quick_ping_capture_launch_id) ||
          !integerQuickPingIdText(row.quick_ping_source_id) || !integerQuickPingIdText(row.quick_ping_generation_id) ||
          !Number.isFinite(Date.parse(row.first_probe_received_at)) || !Number.isFinite(Date.parse(row.last_probe_received_at)) ||
          Date.parse(row.first_probe_received_at) > Date.parse(row.last_probe_received_at)) throw Error('Quick Ping 持久证据无效')
      } else if (row.quick_ping_fact_evidence !== 'UNAVAILABLE' || row.fact_count !== null ||
        row.first_probe_received_at !== null || row.last_probe_received_at !== null ||
        row.quick_ping_capture_launch_id != null || row.quick_ping_source_id != null || row.quick_ping_generation_id != null)
        throw Error('Quick Ping 未知证据被错误填充')
    } else if (row.quick_ping_fact_evidence !== null || row.first_probe_received_at !== null || row.last_probe_received_at !== null ||
      row.quick_ping_capture_launch_id != null || row.quick_ping_source_id != null || row.quick_ping_generation_id != null)
      throw Error('任务证据类型不匹配')
    if (row.quick_ping_deadline_capture_launch_id !== undefined && (
      row.operation !== 'QUICK_PING' || row.state !== 'FAILED' || row.outcome !== 'FAILED'
      || row.fact_count !== null || row.completed_at_ns === null
      || !integerQuickPingIdText(row.source_id) || !integerQuickPingIdText(row.generation_id)
      || !integerQuickPingIdText(row.device_id) || !integerQuickPingIdText(row.address_id) || row.role === null
      || typeof row.quick_ping_deadline_capture_launch_id !== 'string' || !/^[a-f0-9]{32}$/.test(row.quick_ping_deadline_capture_launch_id)
    )) throw Error('Quick Ping 超时任务证据无效')
    if (row.quick_ping_interrupted_raw !== undefined) {
      const evidence = row.quick_ping_interrupted_raw
      if (row.operation !== 'QUICK_PING' || row.state !== 'CANCELLED' || row.outcome !== 'CANCELLED' ||
          row.fact_count !== null || row.completed_at_ns === null || !evidence ||
          !integerQuickPingIdText(row.device_id) || !integerQuickPingIdText(row.address_id) || row.role === null ||
          typeof evidence.capture_launch_id !== 'string' || !/^[a-f0-9]{32}$/.test(evidence.capture_launch_id) ||
          evidence.capture_launch_id === scope.launchId || !Array.isArray(evidence.probes) ||
          evidence.probes.length < 1 || evidence.probes.length > 3 ||
          evidence.probes.some((probe, sequence) => !probe || probe.sequence !== sequence ||
            typeof probe.receipt_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(probe.receipt_sha256)) ||
          new Set(evidence.probes.map(probe => probe.receipt_sha256)).size !== evidence.probes.length)
        throw Error('Quick Ping 中断探测的 Raw 收据无效')
    }
    if (options.time) {
      const lower=BigInt(Date.parse(options.time.from))*1000000n, upper=BigInt(Date.parse(options.time.before))*1000000n
      if (options.time.kind==='QUICK_PING_PROBE') {
        // Backend matches individual probe receipt times; do not infer exact
        // matches from an interval on the client.
        if (row.operation!=='QUICK_PING' || row.quick_ping_fact_evidence!=='COMMITTED_HISTORY' ||
            BigInt(Date.parse(row.first_probe_received_at!))*1000000n>=upper ||
            BigInt(Date.parse(row.last_probe_received_at!))*1000000n<lower) throw Error('探测时间与查询范围不符')
      } else {
        const stamp=options.time.kind==='ADMITTED'?row.admitted_at_ns:row.completed_at_ns
        if (stamp===null || BigInt(stamp)<lower || BigInt(stamp)>=upper) throw Error('任务时间与查询范围不符')
      }
    }
    previous = BigInt(id)
  }
  if (page.next_cursor !== null) {
    const cursor = integerQuickPingIdText(page.next_cursor)
    if (!cursor || previous !== null && BigInt(cursor) > previous ||
      options.cursor !== null && BigInt(cursor) >= BigInt(options.cursor)) throw Error('历史任务游标无效')
  }
  return page
}

export interface ExactPortHistory {
  task_id:IntegerWireId; session_id:IntegerWireId; device_id:IntegerWireId; address_id:IntegerWireId
  site_id:string;launch_id:string;role:'PRIMARY'|'BACKUP'; observed_at_ns:IntegerWireId
  receipt_sha256:string;captured_address:string;vendor:'H3C'|'ZTE'
  evidence:'NATIVE_RAW_REPARSED_COMMITTED_FACTS'|'NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS';items:Record<string,string|null>[]
}
const EXACT_SWITCH_PORT_FIELDS = new Set([
  'interface_name','link_status','protocol_status','description','speed','duplex','interface_type','port_status',
  'pvid','vlan','ip_address','mac_address','status','module_model','module_serial_number','module_vendor',
  'wavelength','transmission_distance','connector_type','temperature','voltage','bias_current','rx_power','tx_power',
  'rx_low_alarm','rx_high_alarm','rx_low_warning','rx_high_warning','tx_low_alarm','tx_high_alarm',
  'tx_low_warning','tx_high_warning','neighbor_sysname','neighbor_interface','neighbor_mac','neighbor_ip',
])
export async function readExactSwitchHistory(scope:{siteId:string;launchId:string;copyReadonly?:boolean},row:PersistedTaskRow,signal:AbortSignal):Promise<ExactPortHistory>{
  const lldp=row.operation==='SWITCH_LLDP'
  if(scope.copyReadonly||!validIntegerId(scope.siteId)||! /^[a-f0-9]{32}$/.test(scope.launchId)||
     !lldp&&row.operation!=='SWITCH_PORT_INVENTORY'||row.state!=='COMPLETED'||row.outcome!=='OBSERVED'||
     !row.raw_receipt_sha256||! /^[a-f0-9]{64}$/.test(row.raw_receipt_sha256)||!integerQuickPingIdText(row.task_id)||
     !integerQuickPingIdText(row.session_id))throw Error('交换机历史任务未核实')
  const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId,session_id:String(row.session_id),receipt_sha256:row.raw_receipt_sha256})
  const result=await apiRequest<ExactPortHistory>(`/api/v2/integer/tasks/history/${row.task_id}/${lldp?'switch-lldp-neighbors':'switch-port-facts'}?${params}`,{signal,coalesce:false})
  signal.throwIfAborted()
  if(!result||result.site_id!==scope.siteId||result.launch_id!==scope.launchId||
     String(result.task_id)!==String(row.task_id)||String(result.session_id)!==String(row.session_id)||
     String(result.device_id)!==String(row.device_id)||String(result.address_id)!==String(row.address_id)||result.role!==row.role||
     String(result.observed_at_ns)!==String(row.completed_at_ns)||result.receipt_sha256!==row.raw_receipt_sha256||
     result.evidence!==(lldp?'NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS':'NATIVE_RAW_REPARSED_COMMITTED_FACTS')||!['H3C','ZTE'].includes(result.vendor)||
     typeof result.captured_address!=='string'||!result.captured_address||!Array.isArray(result.items)||
     result.items.length!==row.fact_count||result.items.length>1000||result.items.some(item=>!item||(lldp?
       typeof item.local_interface!=='string'||!item.local_interface||Object.entries(item).some(([key,value])=>!['local_interface','neighbor_interface','neighbor_mac','neighbor_ip','neighbor_sysname'].includes(key)||value!==null&&(typeof value!=='string'||value.length>1024)):
       typeof item.interface_name!=='string'||!item.interface_name||Object.entries(item).some(([key,value])=>!EXACT_SWITCH_PORT_FIELDS.has(key)||value!==null&&(typeof value!=='string'||value.length>1024)))))throw Error('交换机历史 Facts 与所选任务不一致')
  return result
}
