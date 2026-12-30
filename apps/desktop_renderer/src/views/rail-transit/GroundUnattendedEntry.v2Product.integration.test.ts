// @vitest-environment happy-dom

import { defineComponent, nextTick } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { ElTabs, ElTabPane, ElMessageBox } from 'element-plus'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { IntegerMrMeshCycleStatus } from '../../api/v2IntegerUnattended'
import { clearSiteContext, markSiteContextSwitching, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import type { ActiveRuntimeConfig } from '../../platform/types'
import type { BackendStatus } from '../../../../desktop_electron/src/shared/bridge'

const runtime = vi.hoisted(() => ({
  product: true,
  config: { hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:49991', apiToken: 'synthetic-native-session' } as Omit<ActiveRuntimeConfig, 'integerPersistentReadOnly'> & { integerPersistentReadOnly?: ActiveRuntimeConfig['integerPersistentReadOnly'] },
  listeners: new Set<(status: BackendStatus) => void>(),
  requests: [] as { path: string; query: URLSearchParams; method: string; signal?: AbortSignal | null }[],
  taskRuns: [] as unknown[],
  quickPingTask: undefined as unknown,
  quickPingBatchTasks: undefined as unknown[] | undefined,
  drainState: 'OPEN' as 'OPEN' | 'DRAIN_PENDING' | 'DRAINED' | 'DRAIN_FAILED',
  stopResults: [] as Array<'DRAIN_PENDING' | 'DRAINED' | 'DRAIN_FAILED'>,
  stopGate: undefined as Promise<void> | undefined,
  finiteStopCalls:[] as number[],
  groundSyslog:undefined as {run_id:number;session_id:number;state:string}|undefined,
  groundSyslogTerminalRecovery: false,
  groundSyslogStops:0,
  syslogStopRelease: undefined as boolean | null | undefined,
  syslogStopFailed: false,
  syslogRuntimeOwner: false,
  syslogStatusError: 0,
  syslogAdmitAfterRelease: true,
  failTasks: false,
  taskGate:undefined as Promise<void>|undefined,failStatus:false,loseStopResponse:false,
  statusError: 0,
  wrongStatusLaunch: false,
  failCatalog:false,failListener:false,catalogGate:undefined as Promise<void>|undefined,batchMode:false,acPlanMode:false,
  aggregateAvailable: false,
  aggregateRequestPending: false,
  planBody: undefined as unknown,
  startGate: undefined as Promise<void> | undefined,
  cycle: undefined as Record<string,unknown> | undefined,
  mrMeshCycle: undefined as IntegerMrMeshCycleStatus | undefined,
  ownerStates: {} as Record<string,string>,
  resourceAction:undefined as string|undefined,
  heartbeatBatch: undefined as Record<string,unknown> | undefined,
  liveTargets: undefined as Array<Record<string,unknown>> | undefined,
  reservedOwners: undefined as string[] | undefined, heartbeatReady:false, heartbeatStartBody:undefined as unknown,
  planCapability:false, switchPlanMode:false, savedPlan:undefined as Record<string,unknown>|undefined, savedPutBody:undefined as unknown,syslogStartResult:"PARTIAL",
  opticalPlanMode: false, ambiguousControllerAddress: false, mixedPlanMode: false,
}))
vi.mock('../../router/v2ProductGuard', () => ({ isV2ProductMode: () => runtime.product }))
vi.mock('../../platform/runtime', async importOriginal => ({
  ...await importOriginal<typeof import('../../platform/runtime')>(),
  getRuntimeConfig: () => runtime.config,
  resolveApiUrl: (path: string) => runtime.config.apiBaseUrl + path,
  onPlatformRuntimeStatusChanged: (listener: (status: BackendStatus) => void) => {
    runtime.listeners.add(listener)
    return () => runtime.listeners.delete(listener)
  },
}))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true, isFeatureVisible: () => true }))
vi.mock('./GroundUnattendedView.vue', () => ({ __esModule: true, name: 'GroundUnattendedView', __isTeleport: false, __isKeepAlive: false, __v_isVNode: false, default: defineComponent({
  name: 'LegacyGroundParent', template: '<div data-testid="legacy-ground" />',
}) }))
vi.mock('./GroundExecutionModes.vue', () => ({ __esModule: true, name: 'GroundExecutionModes', __isTeleport: false, __isKeepAlive: false, __v_isVNode: false, default: defineComponent({ template: '<div data-testid="execution" />' }) }))
vi.mock('../../components/ground-unattended/QuickPingChart.vue', () => ({ default: defineComponent({ template: '<div />' }) }))
vi.mock('../../components/ground-unattended/GroundPingChart.vue', () => ({ default: defineComponent({ template: '<div data-testid="committed-chart" />' }) }))

import GroundUnattendedEntry from './GroundUnattendedEntry.vue'
// Load the actual modules once before assertions; cold Vite compilation is
// not product timing evidence and must not exhaust the async route wait.
import './GroundNativeEntry.vue'
import './HeartbeatPage.vue'
import './SyslogPage.vue'
import './QuickPingPage.vue'
import '../V2ProductUnavailableView.vue'

const siteId = '41', launchId = 'a'.repeat(32)
const scope = { siteId, launchId }
const binding = { model: 'netconsole-v2-integer', schema_version: 1, site_id: 41, launch_id: launchId }
const listener = { address: '0.0.0.0', port: 5514, tcp_enabled: true, udp_enabled: true, revision: 'b'.repeat(64) }
const device = { device_id: 4, name: '已登记检测设备', kind: 'switch', org_id: null, retired: false }
const acDevice = { ...device, device_id: 19, name: "Ground AC", kind: "ac" }
const meshAcDevice = { ...acDevice, device_id: 29, name: 'Mesh AC' }
const fitApDevice = { ...device, device_id: '9007199254740993', name: '轨旁 AP', kind: 'fit_ap' }
const batchDevices=[
  {...device,org_id:15,primary_address:'192.0.2.10',backup_address:'192.0.2.11'},
  {...device,device_id:6,name:'已退役设备',org_id:15,retired:true,primary_address:'192.0.2.12',backup_address:null},
  {...device,device_id:7,name:'仅主管理设备',org_id:15,primary_address:'192.0.2.13',backup_address:null},
  {...device,device_id:8,name:'地址已变更设备',org_id:15,primary_address:'192.0.2.14',backup_address:null},
  {...device,device_id:9,name:'下级组织设备',org_id:16,primary_address:'192.0.2.15',backup_address:'192.0.2.16'},
  {...device,device_id:10,name:'原生目标不可用设备',org_id:16,primary_address:'192.0.2.17',backup_address:null},
]


function response(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } })
}
function emitRuntime(status: BackendStatus) {
  runtime.listeners.forEach(listener => listener(status))
}

function aggregateSnapshot() {
  const state = runtime.drainState
  const drained = state === 'DRAINED', failed = state === 'DRAIN_FAILED'
  const activeOwner = { configured: true, state: drained || failed ? 'STOPPED' : 'RUNNING', drain: drained || failed ? 'DRAINED' : 'UNCONFIRMED' }
  const readyOwner = { ...activeOwner, state: drained || failed ? 'STOPPED' : 'READY' }
  return { ...binding, state, availability: 'ALL_CONFIGURED', terminal_for_launch: state !== 'OPEN', aggregate_start_available: runtime.aggregateAvailable && state === 'OPEN' && !runtime.cycle?.active && !runtime.cycle?.local_stop_pending && !runtime.cycle?.local_stop_available && !runtime.aggregateRequestPending,aggregate_request_pending:runtime.aggregateRequestPending,
    ...(runtime.cycle ? {cycle:runtime.cycle} : {}),
    ...(runtime.mrMeshCycle ? {mr_mesh_cycle:runtime.mrMeshCycle} : {}),
    ...(runtime.groundSyslog && (state === 'OPEN' || drained)
      ? { ground_syslog_run: drained ? { ...runtime.groundSyslog, state: 'ARCHIVED' } : runtime.groundSyslog }
      : {}),
    ...(runtime.groundSyslogTerminalRecovery && (failed || drained) ? { ground_syslog_terminal_recovery: {
      run_id: 10, session_id: 11, previous_drain: 'FINALIZATION_FAILED', state: drained ? 'RECOVERED' : 'RETRY_AVAILABLE',
    } } : {}),
    ...(runtime.heartbeatBatch ? {heartbeat_batch:runtime.heartbeatBatch} : {}),
    ...(runtime.liveTargets ? {live_targets:runtime.liveTargets} : {}),
    ...(runtime.reservedOwners ? {aggregate_reserved_owners:runtime.reservedOwners} : {}),
    ...(runtime.switchPlanMode ? {switch_cycle_operations:['SWITCH_LLDP','SWITCH_PORT_INVENTORY']} : {}),
    owners: {
      quick_ping: {...activeOwner,state:runtime.ownerStates.quick_ping||activeOwner.state}, heartbeat: {...activeOwner,state:runtime.ownerStates.heartbeat||activeOwner.state},
      syslog: failed ? { ...activeOwner, drain: 'FINALIZATION_FAILED' } : {...activeOwner,state:runtime.ownerStates.syslog||activeOwner.state},
      fit_ap_optical: readyOwner, switch_lldp: readyOwner, switch_port_inventory: readyOwner, ac_fit_ap_resources: readyOwner, ac_mesh_link: readyOwner, config_snapshot: readyOwner, device_diagnostic: readyOwner,
      mr_mesh_link: runtime.mrMeshCycle?.active ? { ...activeOwner, state: 'OWNED' } : readyOwner,
    } }
}
function installTransport() {
  // Real API client, auth headers, URL and V2 response validators; only the
  // fixture transport substitutes for a live Windows Host.
  vi.stubGlobal('fetch', vi.fn(async (input: string | URL, options: RequestInit) => {
    const url = new URL(String(input))
    const method = options?.method || 'GET'
    runtime.requests.push({ path: url.pathname, query: url.searchParams, method, signal: options?.signal })
    if (!url.pathname.startsWith('/api/v2/integer/')) return response({ detail: 'unexpected legacy API' }, 403)
    expect(new Headers(options.headers).get('x-netconsole-session')).toBe(runtime.config.apiToken)
    if (url.searchParams.has('site_id')) expect(url.searchParams.get('site_id')).toBe(siteId)
    if (url.searchParams.has('launch_id')) expect(url.searchParams.get('launch_id')).toBe(launchId)
    const path = url.pathname.replace('/api/v2/integer/', '')
    if(runtime.batchMode&&path==='catalog/organizations')return response({...binding,items:[
      {org_id:15,parent_org_id:null,name:'仁和站',kind:'station',retired:false},
      {org_id:16,parent_org_id:15,name:'站内设备',kind:'group',retired:false},
    ],has_more:false,next_cursor:null})
    if(runtime.batchMode&&path==='catalog/devices'&&url.searchParams.get('org_id')==='15'){
      expect(url.searchParams.get('inventory')).toBe('true')
      expect(url.searchParams.get('limit')).toBe('24')
      const more=url.searchParams.get('after_id')==='7'
      return response({...binding,items:more?batchDevices.slice(3):batchDevices.slice(0,3),has_more:!more,next_cursor:more?null:7})
    }
    if(runtime.batchMode&&/^catalog\/devices\/(?:[4-9]|10)$/.test(path)){
      const row=batchDevices.find(item=>String(item.device_id)===path.split('/').at(-1))!
      const addresses=[{address_id:row.device_id===4?5:row.device_id*10,role:'PRIMARY',address:row.device_id===8?'192.0.2.99':row.primary_address},
        ...(row.backup_address?[{address_id:row.device_id*10+1,role:'BACKUP',address:row.backup_address}]:[])]
      return response({...binding,device:row,controller_id:null,ports:{items:[],has_more:false,next_cursor:null},addresses:{items:addresses,has_more:false,next_cursor:null}})
    }
    if(runtime.batchMode&&path==='quick-ping/target'&&url.searchParams.get('device_id')){
      const id=Number(url.searchParams.get('device_id')),addressId=Number(url.searchParams.get('address_id'))
      const row=batchDevices.find(item=>item.device_id===id)!
      if(id===10)return response({detail:'target unavailable'},403)
      const backup=addressId===id*10+1
      return response({...binding,device_id:id,address_id:addressId,role:backup?'BACKUP':'PRIMARY',address:backup?row.backup_address:row.primary_address,
        configuration:{probe_count:3,interval_ms:1000,timeout_ms:1000,packet_size:32}})
    }
    if(path==='unattended/syslog-runs/10/stop'){
      expect(url.searchParams.get('session_id')).toBe('11')
      runtime.groundSyslogStops++
      if(runtime.groundSyslogTerminalRecovery){
        runtime.drainState='DRAINED'
        runtime.groundSyslog={run_id:10,session_id:11,state:'ARCHIVED'}
        return response({...binding,run_id:10,session_id:11,drain:'DRAINED',archive_confirmed:true})
      }
      const pending=runtime.groundSyslogStops===1
      runtime.groundSyslog={run_id:10,session_id:11,state:pending?'UNCONFIRMED':'ARCHIVED'}
      return response({...binding,run_id:10,session_id:11,drain:pending?'DRAIN_PENDING':'DRAINED',archive_confirmed:!pending},pending?202:200)
    }
    switch (path) {
      case 'unattended/plan/pause':
      case 'unattended/plan/resume':
      case 'unattended/plan': {
        if (method === 'DELETE' || method === 'POST') {
          expect(url.searchParams.get('site_id')).toBe('41')
          expect(url.searchParams.get('launch_id')).toBe(launchId)
          const token = (runtime.savedPlan?.management as {action_token:string}).action_token
          const resume = path.endsWith('/resume')
          expect(JSON.parse(String(options.body))).toEqual({expected_revision:'b'.repeat(64),action_token:token,
            ...(resume ? {syslog_revision:null} : {})})
          if (method === 'DELETE') return response({...binding, revision:null,plan:null,management:{state:'ABSENT'}})
          return response({...runtime.savedPlan,start_results:[{owner:'quick_ping',status:'ACCEPTED'}],management:{state:resume?'ACTIVE':'PAUSE_PENDING'}},202)
        }
        if(!runtime.planCapability)return response({detail:'unsupported'},404)
        if(method==='GET')return response(runtime.savedPlan??{...binding,schema_ready:false,revision:null,plan:null})
        runtime.savedPutBody=JSON.parse(String(options.body))
        type Endpoint = {device_id:string;address_id:string;role:string;address:string}
        const body=runtime.savedPutBody as {plan:{quick_ping_targets:Array<{device_id:string;address_id:string}>;heartbeat_targets:Array<{device_id:string;address_id:string}>;ac_resource_targets?:Endpoint[];switch_targets?:Array<Endpoint & {operation:string}>;
          fit_ap_optical_targets?:Array<Endpoint & {ac_id:string;ac_address_id:string;ac_address:string}>;ac_mesh_targets?:Endpoint[];
          syslog:boolean;period_seconds:number|null}}
        const review=(rows:typeof body.plan.quick_ping_targets)=>rows.map(row=>({device_id:Number(row.device_id),address_id:Number(row.address_id),state:'READY',device_name:'已登记检测设备',role:'PRIMARY',address:'192.0.2.10',reason:null}))
        const reviewAc=(rows:NonNullable<typeof body.plan.ac_resource_targets>)=>rows.map(row=>({...row,
          device_id:Number(row.device_id),address_id:Number(row.address_id),state:'READY',device_name:'Ground AC',reason:null}))
        runtime.savedPlan={...binding,schema_ready:true,revision:'c'.repeat(64),plan:{...body.plan,quick_ping_targets:review(body.plan.quick_ping_targets),heartbeat_targets:review(body.plan.heartbeat_targets),
          ...(body.plan.ac_resource_targets ? {ac_resource_targets:reviewAc(body.plan.ac_resource_targets)} : {}),
          ...(body.plan.ac_mesh_targets ? {ac_mesh_targets:reviewAc(body.plan.ac_mesh_targets)} : {}),
          ...(body.plan.fit_ap_optical_targets ? {fit_ap_optical_targets:body.plan.fit_ap_optical_targets.map(row => ({
            ...row, state:'READY', reason:null, device_name:fitApDevice.name, ac_name:acDevice.name,
          }))} : {}),
          ...(body.plan.switch_targets ? {switch_targets:body.plan.switch_targets.map(row=>({...row,device_id:Number(row.device_id),
            address_id:Number(row.address_id),state:'READY',device_name:device.name,reason:null}))} : {})}}
        return response(runtime.savedPlan)
      }
      case 'unattended/status': {
        if (runtime.statusError || runtime.failStatus) return response({ detail: 'status unavailable' }, runtime.statusError || 503)
        const status = aggregateSnapshot()
        return response(runtime.wrongStatusLaunch ? { ...status, launch_id: 'wrong-launch' } : status)
      }
      case 'unattended/live-summary': {
        expect(url.searchParams.get('device_id')).toBe('4')
        expect(url.searchParams.get('address_id')).toBe('5')
        expect(url.searchParams.get('kind')).toBe('QUICK_PING')
        const end=1800000000000,start=end-300000
        return response({...binding,kind:'QUICK_PING',device_id:4,address_id:5,role:'PRIMARY',address:'192.0.2.10',
          coverage:'COMMITTED_LOCAL_SOURCE_FACTS_ONLY',start_ms:start,end_ms:end,bucket_ms:5000,observed:2,lost:1,event_total:1,event_page:1,more_events:false,
          buckets:Array.from({length:60},(_,i)=>({start_ms:start+i*5000,observed:i===1?2:0,lost:i===1?1:0,
            mean_rtt_ms:i===1?4:null,loss_percent:i===1?50:null})),
          events:[{first_ms:start+5000,last_loss_ms:start+5000,recovered_ms:null,lost:1}]})
      }

      case 'unattended/live-loss-groups': {
        expect(url.searchParams.get('group_page')).toBe('1')
        const end=1800000000000,start=end-300000
        return response({...binding,coverage:'COMMITTED_LOCAL_SOURCE_FACTS_ONLY',start_ms:start,end_ms:end,group_page:1,group_total:1,more_groups:false,
          groups:[{device_id:4,address_id:5,role:'PRIMARY',address:'192.0.2.10',sources:[
            {kind:'HEARTBEAT',status:'UNAVAILABLE',observed:null,lost:null,event_total:null,events:[]},
            {kind:'QUICK_PING',status:'READY',observed:2,lost:1,event_total:1,events:[{first_ms:start+5000,last_loss_ms:start+5000,recovered_ms:null,lost:1}]},
          ]}]})
      }
      case 'unattended/tasks': await runtime.taskGate;return runtime.failTasks ? response({ detail: 'Task evidence unavailable' }, 403) : response({
        ...aggregateSnapshot(), coverage: 'CURRENT_HOST_BOUND_ONLY',
        quick_ping_task: runtime.quickPingTask ? { status: 'READ', task: runtime.quickPingTask } : { status: 'NOT_BOUND', task: null },
        ...(runtime.quickPingBatchTasks ? { quick_ping_batch_tasks: runtime.quickPingBatchTasks } : {}),
        other_runs: runtime.taskRuns,
      })
      case 'unattended/start': {
        runtime.planBody = JSON.parse(String(options.body))
        await runtime.startGate
        const selected=runtime.planBody as {quick_ping_targets:unknown[];heartbeat_targets:unknown[];ac_resource_targets?:unknown[];switch_targets?:unknown[];
          fit_ap_optical_targets?:unknown[];ac_mesh_targets?:unknown[];syslog:boolean;period_seconds?:number}
        if (selected.fit_ap_optical_targets?.length && selected.ac_mesh_targets?.length) {
          runtime.cycle = {active:false,state:'FAILED',period_seconds:selected.period_seconds,rounds_started:1,rounds_completed:1,generation:23,
            local_stop_available:true,local_stop_pending:false,syslog_ownership:'RETAINED_INDEPENDENT',
            last_results:[{owner:'quick_ping',status:'COMPLETED'}, {owner:'heartbeat',status:'COMPLETED'},
              {owner:'fit_ap_optical',status:'COMPLETED'}, {owner:'ac_mesh_link',status:'PARTIAL'}],fault:'AC_MESH_ROUND_INCOMPLETE'}
          runtime.reservedOwners = ['quick_ping', 'heartbeat', 'fit_ap_optical', 'ac_mesh_link']
          runtime.taskRuns = [
            {owner:'fit_ap_optical',identity_origin:'HOST_BOUND_SESSION',run_id:null,session_id:25,tasks_binding:'READ',tasks:[
              {task_id:24,session_id:25,operation:'FIT_AP_OPTICAL',state:'COMPLETED',outcome:'OBSERVED',fact_count:1},
            ]},
            {owner:'ac_mesh_link',identity_origin:'HOST_BOUND_SESSION',run_id:null,session_id:28,tasks_binding:'READ',tasks:[
              {task_id:27,session_id:28,operation:'AC_MESH_LINK',state:'RAW_ONLY',outcome:'RAW_ONLY',fact_count:null},
            ]},
          ]
          return response({...aggregateSnapshot(),start_results:[{owner:'quick_ping',status:'ACCEPTED'},
            {owner:'heartbeat',status:'QUEUED'}, {owner:'fit_ap_optical',status:'ACCEPTED'},
            {owner:'ac_mesh_link',status:'PARTIAL'}, {owner:'syslog',status:'RETAINED'}]},202)
        }
        const dedicatedOwner = selected.fit_ap_optical_targets?.length ? 'fit_ap_optical' : selected.ac_mesh_targets?.length ? 'ac_mesh_link' : undefined
        if (dedicatedOwner) {
          const queued = dedicatedOwner === 'ac_mesh_link'
          runtime.cycle={active:true,state:queued?'RUNNING':'WAITING',period_seconds:selected.period_seconds,rounds_started:1,rounds_completed:queued?0:1,generation:22,
            local_stop_available:true,local_stop_pending:false,syslog_ownership:'NONE',
            last_results:[{owner:dedicatedOwner,status:queued?'QUEUED':'COMPLETED'}],fault:null}
          runtime.reservedOwners=[dedicatedOwner]
          return response({...aggregateSnapshot(),start_results:[{owner:dedicatedOwner,status:'QUEUED'}]},202)
        }
        if (selected.switch_targets?.length) {
          return response({...aggregateSnapshot(), start_results:[{owner:'switch_collection',status:'QUEUED'}]},202)
        }
        if (selected.ac_resource_targets?.length) {
          runtime.cycle={active:true,state:'WAITING',period_seconds:5,rounds_started:1,rounds_completed:1,generation:21,
            local_stop_available:true,local_stop_pending:false,syslog_ownership:'NONE',
            last_results:[{owner:'ac_fit_ap_resources',status:'COMPLETED'}],fault:null}
          runtime.reservedOwners=['ac_fit_ap_resources']
          return response({...aggregateSnapshot(), start_results:[{owner:'ac_fit_ap_resources',status:'QUEUED'}]},202)
        }
        if(!selected.quick_ping_targets.length && !selected.heartbeat_targets.length || !selected.syslog) return response({
          ...aggregateSnapshot(),start_results:[
            ...(selected.quick_ping_targets.length?[{owner:'quick_ping',status:'QUEUED'}]:[]),
            ...(selected.heartbeat_targets.length?[{owner:'heartbeat',status:'QUEUED'}]:[]),
            ...(selected.syslog?[{owner:'syslog',status:'ACCEPTED'}]:[]),
          ]},202)
        runtime.cycle={active:true,state:'WAITING',period_seconds:7,rounds_started:1,rounds_completed:1,
          last_results:[{owner:'heartbeat',status:'PARTIAL'},{owner:'quick_ping',status:'COMPLETED'}],fault:null}
        runtime.liveTargets=[{kind:'QUICK_PING',device_id:4,address_id:5,role:'PRIMARY',address:'192.0.2.10'}, {kind:'HEARTBEAT',device_id:4,address_id:5,role:'PRIMARY',address:'192.0.2.10'}]
        runtime.heartbeatBatch={active:false,state:'PARTIAL',round:1,complete_windows:true,items:[
          {device_id:4,address_id:5,address:'192.0.2.10',role:'PRIMARY',state:'PARTIAL',reason:null,run_id:9,
           task_count:16,observed:1,raw_only:0,unobserved:15,failed:0,pending:0},
        ]}
        return response({...aggregateSnapshot(),start_results:[
          {owner:'heartbeat',status:'QUEUED'},{owner:'syslog',status:runtime.syslogStartResult},{owner:'quick_ping',status:'QUEUED'},
        ]},202)
      }
      case 'unattended/cycle/stop': {
        const {generation}=JSON.parse(String(options.body));runtime.finiteStopCalls.push(generation)
        expect(generation).toBe(runtime.cycle?.generation)
        if(runtime.finiteStopCalls.length===1){
          runtime.cycle={...runtime.cycle,active:false,state:'STOPPING',local_stop_pending:true}
          return response(aggregateSnapshot(),202)
        }
        runtime.cycle={...runtime.cycle,active:false,state:'STOPPED',local_stop_pending:false,local_stop_available:false}
        runtime.reservedOwners=[];runtime.ownerStates.quick_ping='STOPPED'
        return response(aggregateSnapshot())
      }
      case 'unattended/stop': {
        await runtime.stopGate
        if(runtime.loseStopResponse){runtime.loseStopResponse=false;runtime.failStatus=true;return response({detail:'stop reply lost'},503)}
        runtime.drainState = runtime.stopResults.shift() || 'DRAINED'
        if (runtime.mrMeshCycle) {
          const active = runtime.drainState === 'DRAIN_PENDING' && runtime.mrMeshCycle.active
          runtime.mrMeshCycle = { ...runtime.mrMeshCycle, active, state: active ? 'stopping' : 'stopped' }
        }
        return response(aggregateSnapshot(), runtime.drainState === 'DRAIN_PENDING' ? 202 : runtime.drainState === 'DRAIN_FAILED' ? 503 : 200)
      }
      case 'heartbeat/status': return response(runtime.heartbeatReady ? {...binding,run_id:null,state:'READY',drained:true,drain_unconfirmed:false,runtime_selection_required:true,runtime_admission:true} : { ...binding, run_id: 7, state: 'RUNNING', drained: false, drain_unconfirmed: false })
      case 'heartbeat/start': {runtime.heartbeatStartBody=JSON.parse(String(options.body));return response({...binding,run_id:7,state:'RUNNING',drained:false,drain_unconfirmed:false,runtime_selection_required:true,runtime_admission:true,target:{device_id:4,address_id:5,role:'PRIMARY',address:'192.0.2.10'}},202)}
      case 'heartbeat/history/scope': return response({})
      case 'heartbeat/stop': return response({ ...binding, run_id: 7, state: 'COMPLETED', drained: true, drain_unconfirmed: false })
      case 'heartbeat/readback': return response({ ...binding, run_id: 7, count: 1, readback: [{
        run_id: 7, sequence: 1, site_id: 41, source_id: 2, generation_id: 3, device_id: 4, address_id: 5,
        role: 'PRIMARY', received_at: '2026-12-22T05:00:00Z', probe_sequence: 0, outcome: 'REPLY', rtt_ms: 4, timeout_ms: 100,
      }] })
      case 'syslog/status': return runtime.syslogStatusError ? response({ detail: 'Syslog status unavailable' }, runtime.syslogStatusError) : response({ ...binding, state: runtime.syslogStopFailed ? 'UNAVAILABLE' : 'READY',
        saved_listener: listener, address: null, tcp_address: null, udp_address: null,
        ...(runtime.syslogRuntimeOwner ? { runtime_owner: true, runtime_admission: !runtime.syslogStopFailed || runtime.syslogAdmitAfterRelease && runtime.syslogStopRelease === true } : {}),
        loss: runtime.syslogStopFailed ? { failure_code: 'PUBLICATION_FAILED' } : {},
        ...(runtime.syslogStopFailed && typeof runtime.syslogStopRelease === 'boolean' ? {
          resources_released: runtime.syslogStopRelease, restart_available: runtime.syslogStopRelease,
          previous_stop_failure: { failure_code: 'PUBLICATION_FAILED' },
        } : {}),
      })
      case 'syslog/config': return runtime.failListener?response({detail:'listener unavailable'},503):response({ ...binding, saved_listener: listener })
      case 'syslog/history/scope': return response({})
      case 'syslog/reopen': return response({ ...binding, state: 'RUNNING', saved_listener: listener, address: null,
        tcp_address: { host: '0.0.0.0', port: 5514 }, udp_address: { host: '0.0.0.0', port: 5514 }, loss: {},
        ...(runtime.syslogRuntimeOwner ? { runtime_owner: true, runtime_admission: false } : {}),
        ...(runtime.syslogStopFailed ? { previous_stop_failure: { failure_code: 'PUBLICATION_FAILED' } } : {}),
      })
      case 'syslog/stop': {
        if (runtime.syslogStopRelease !== undefined) {
          runtime.syslogStopFailed = true
          return response({ detail: 'integer Syslog drain not confirmed' }, 503)
        }
        return response({ ...binding, state: 'STOPPED', saved_listener: listener, address: null, tcp_address: null, udp_address: null, loss: {} })
      }
      case 'ready': return response({ ...binding, status: 'ready', profile: 'persistent-readonly',
        ...(runtime.resourceAction?{collection_disk_resources:{free_bytes:runtime.resourceAction==='STOP_CAPTURE'?0:512*1024**2,
          finite_raw_headroom_bytes:16*1024**2,minimum_remaining_bytes:128*1024**2,host_cpu_percent:12.5,backend_rss_bytes:64*1024**2,
          action:runtime.resourceAction,reasons:runtime.resourceAction==='STOP_CAPTURE'?['DISK_RESERVE']:['PERSISTENCE_SLOW']},
          collection_finite_budget:{dispatched_slots:1,pending_tickets:1,parked_native_slots:1,max_active_slots:2,max_admitted_tickets:6,reserved_raw_bytes:1024,raw_budget_bytes:1048576,admission_closed:false}}:{}) })
      case 'quick-ping/target': return response({ ...binding, device_id: 4, address_id: 5, role: 'PRIMARY', address: '192.0.2.10',
        configuration: { probe_count: 3, interval_ms: 1000, timeout_ms: 1000, packet_size: 32 } })
      case 'quick-ping/status': return response({ ...binding, status: 'ready' })
      case 'quick-ping/start': return response({ ...binding, status: 'completed', task_id: 8, session_id: 9, completion_witness: 'PERSISTED' })
      case 'quick-ping/history': return response({ ...binding, task_id: 8, session_id: 9,
        target: { device_id: 4, address_id: 5, role: 'PRIMARY', approved_address: '192.0.2.10' }, has_more: false, next_cursor: null,
        facts: [0, 1, 2].map(probe_sequence => ({ probe_sequence, received_at: '2026-12-22T05:00:00Z', outcome: 'REPLY', rtt_ms: 4 })) })
      case 'catalog/devices': await runtime.catalogGate;return runtime.failCatalog?response({detail:'Catalog unavailable'},503):response({ ...binding,
        items: [device,...(runtime.acPlanMode ? [acDevice] : []),...(runtime.opticalPlanMode ? [fitApDevice] : []),
          ...(runtime.mixedPlanMode ? [meshAcDevice] : [])], has_more: false, next_cursor: null })
      case 'catalog/devices/29': return response({ ...binding, device:meshAcDevice, controller_id:null,
        ports:{items:[],has_more:false,next_cursor:null}, addresses:{items:[{address_id:30,role:'PRIMARY',address:'192.0.2.92'}],
          has_more:false,next_cursor:null} })
      case 'catalog/devices/9007199254740993': return response({ ...binding, device:fitApDevice, controller_id:19,
        ports:{items:[],has_more:false,next_cursor:null}, addresses:{items:[{address_id:50,role:'PRIMARY',address:'192.0.2.50'},
          {address_id:51,role:'BACKUP',address:'192.0.2.51'}],has_more:false,next_cursor:null} })
      case 'catalog/devices/19': return response({ ...binding, device: acDevice, controller_id: null,
        ports: { items: [], has_more: false, next_cursor: null }, addresses: { items: [
          { address_id: 20, role: 'PRIMARY', address: '192.0.2.90' },
          { address_id: 21, role: 'BACKUP', address: '192.0.2.81' },
          ...(runtime.ambiguousControllerAddress ? [{ address_id: 22, role: 'BACKUP', address: '192.0.2.82' }] : []),
        ], has_more: false, next_cursor: null } })
      case 'catalog/devices/4': return response({ ...binding, device, controller_id: null, ports: { items: [], has_more: false, next_cursor: null },
        addresses: { items: [{ address_id: 5, role: 'PRIMARY', address: '192.0.2.10' }], has_more: false, next_cursor: null } })
      default: return response({ detail: 'unexpected native API' }, 403)
    }
  }))
}

async function openPage(tab: string, routed = false, productRoute = false) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{
    path: '/rail-transit/ground-unattended', name: 'ground-unattended', component: GroundUnattendedEntry,
    props: route => ({ initialTab: typeof route.query.tab === 'string' ? route.query.tab : '' }),
  }, { path: '/rail-transit/ground-unattended-replay', name: 'ground-unattended-replay', component: defineComponent({ template: '<div data-testid="ground-replay-route" />' }) }] })
  if (productRoute) {
    const { visibleV2ProductNavigation, flattenNavigation } = await import('../../navigation/registry')
    const { appRoutes } = await import('../../router/routes')
    const { enforceV2ProductRoute } = await vi.importActual<typeof import('../../router/v2ProductGuard')>('../../router/v2ProductGuard')
    const entries = flattenNavigation(visibleV2ProductNavigation()).filter(e => e.route_name === 'ground-unattended')
    expect(entries).toHaveLength(1)
    const record = appRoutes.flatMap(r => r.children ?? []).find(r => r.name === entries[0].route_name)!
    expect(record.meta?.navigationId).toBe(entries[0].navigation_id)
    expect('/'+record.path).toBe(entries[0].route_path)
    router.addRoute({...record,path:'/'+record.path})
    router.beforeEach(to => enforceV2ProductRoute(to,true))
  }
  await router.push({ name: 'ground-unattended', query: { tab, fixture: 'preserve' }, hash: '#history' })
  await router.isReady()
  const wrapper = mount(routed ? RouterView : GroundUnattendedEntry, {
    ...(routed ? {} : { props: { initialTab: tab } }),
    global: { plugins: [createPinia(), router], components: { ElTabs, ElTabPane },
      stubs: {
        ElButton: { props: ['disabled', 'loading'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>' },
        ElTag: { name: 'ElTag', template: '<span><slot /></span>' },
        ElAlert: { props: ['title'], template: '<div role="alert">{{title}}</div>' },
        ElSelect: { name:'ElSelect', template: '<div><slot /></div>' }, ElOption: true, ElDatePicker: true,
        ElInput: { template:'<input />' },
        ElCheckbox: { props:['modelValue','disabled'], emits:['update:modelValue'], template:`<label><input type="checkbox" :checked="modelValue" :disabled="disabled" @change="$emit('update:modelValue',$event.target.checked)"/><slot/></label>` },
      },
    },
  })
  return Object.assign(wrapper, { routeRouter: router })
}
async function waitPage(wrapper: Awaited<ReturnType<typeof openPage>>, selector: string) {
  await vi.waitFor(() => expect(wrapper.find(selector).exists()).toBe(true), { timeout: 6000 })
  await flushPromises()
}
function countPath(path: string) { return runtime.requests.filter(request => request.path.endsWith(path)).length }
function assertNoLegacy() { expect(runtime.requests.every(request => request.path.startsWith('/api/v2/integer/'))).toBe(true) }

beforeEach(() => {
  runtime.product = true
  runtime.switchPlanMode = false
  runtime.opticalPlanMode = false; runtime.ambiguousControllerAddress = false; runtime.mixedPlanMode = false
  runtime.config.integerPersistentReadOnly = scope
  runtime.requests.length = 0
  runtime.taskRuns = []
  runtime.quickPingTask = undefined
  runtime.quickPingBatchTasks = undefined
  runtime.mrMeshCycle = undefined
  runtime.statusError = 0; runtime.wrongStatusLaunch = false
  runtime.groundSyslogTerminalRecovery = false
  runtime.drainState = 'OPEN'; runtime.stopResults = []; runtime.stopGate = undefined; runtime.failTasks = false;runtime.taskGate=undefined;runtime.failStatus=false;runtime.loseStopResponse=false; runtime.failCatalog=false;runtime.failListener=false;runtime.catalogGate=undefined;runtime.batchMode=false;runtime.acPlanMode=false
  runtime.finiteStopCalls=[];runtime.groundSyslog=undefined;runtime.groundSyslogStops=0;runtime.aggregateAvailable=false;runtime.aggregateRequestPending=false;runtime.planBody=undefined;runtime.startGate=undefined;runtime.cycle=undefined;runtime.ownerStates={};runtime.resourceAction=undefined;runtime.heartbeatBatch=undefined;runtime.liveTargets=undefined;runtime.reservedOwners=undefined;runtime.heartbeatReady=false;runtime.heartbeatStartBody=undefined;runtime.planCapability=false;runtime.savedPlan=undefined;runtime.savedPutBody=undefined;runtime.syslogStartResult="PARTIAL"
  runtime.syslogStopRelease = undefined; runtime.syslogStopFailed = false
  runtime.syslogRuntimeOwner = false; runtime.syslogStatusError = 0; runtime.syslogAdmitAfterRelease = true
  runtime.listeners.clear()
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: siteId, display_name: 'Synthetic site', revision: launchId })
  installTransport()
})
afterEach(() => {
  setSiteContextMode('legacy'); clearSiteContext()
  vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); runtime.listeners.clear()
})

describe('GroundUnattendedEntry V2 product integration — actual mature native pages', () => {
  it('withholds lifecycle writes when the action token is missing', async()=>{
    runtime.planCapability=true
    runtime.savedPlan={...binding,schema_ready:true,revision:'b'.repeat(64),plan:{quick_ping_targets:[],heartbeat_targets:[],syslog:true,period_seconds:null},
      management:{state:'ACTIVE',plan_generation:'1',action_token:null,can_pause:true,can_resume:false,can_delete:false}}
    const wrapper=await openPage('heartbeat')
    try {
      await waitPage(wrapper,'[aria-label="驻留计划管理"]')
      const button=(label:string)=>wrapper.findAll('button').find(b=>b.text()===label)!
      await button('核对驻留计划').trigger('click')
      await vi.waitFor(()=>expect(button('暂停计划').attributes('disabled')).toBeDefined())
      expect(runtime.requests.some(r=>r.method!=='GET' && r.path.includes('/plan'))).toBe(false)
    } finally { wrapper.unmount() }
  })
  it.each([
    ['ACTIVE','暂停计划','暂停已受理'],
    ['PAUSED','按已保存方案启动或恢复','启动请求已受理'],
    ['STOPPED','删除已保存方案','已删除保存的方案'],
  ])('reviews %s before changing a resident plan through the native Product page',async(state,label,notice)=>{
    runtime.planCapability=true
    runtime.savedPlan={...binding,schema_ready:true,revision:'b'.repeat(64),
      management:{state,plan_generation:'7',action_token:'d'.repeat(64),can_pause:state==='ACTIVE',
        can_resume:state==='PAUSED',can_delete:state==='STOPPED'},
      plan:{quick_ping_targets:[{device_id:4,address_id:5,state:'READY',device_name:'站点设备',role:'PRIMARY',address:'192.0.2.10',reason:null}],
        heartbeat_targets:[],syslog:false,period_seconds:7}}
    const wrapper=await openPage('heartbeat',true,true)
    try {
      await waitPage(wrapper,'[aria-label="驻留计划管理"]')
      const action=(name:string)=>wrapper.findAll('button').find(b=>b.text()===name)!
      await action('核对驻留计划').trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('站点设备'))
      expect(wrapper.text()).not.toContain('d'.repeat(64))
      await action(label).trigger('click')
      await action('确认'+label).trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain(notice))
      expect(action('确认'+label)).toBeUndefined()
    } finally {wrapper.unmount()}
  })

  it('distinguishes observed execution and eligibility from the configured period', async () => {
    runtime.cycle={active:true,state:'WAITING',period_seconds:7,rounds_started:1,rounds_completed:1,last_results:[],fault:null,
      last_execution_time_ns:'1700000000000000000',next_eligible_time_ns:'1700000010000000000'}
    const wrapper=await openPage('heartbeat')
    try {
      await waitPage(wrapper,'.native-heartbeat-page')
      expect(wrapper.text()).toContain('上次执行记录 2023-11-14 22:13:20.000 UTC')
      expect(wrapper.text()).toContain('最早可执行 2023-11-14 22:13:30.000 UTC')
    } finally { wrapper.unmount() }
  })
  it.each([['quick_ping',true],['heartbeat',false],[undefined,false]])('permits only independent real Heartbeat start with a verified %s aggregate reservation',async(owner,allowed)=>{
    runtime.cycle={active:true,state:'WAITING',period_seconds:7,rounds_started:1,rounds_completed:1,last_results:[{owner:owner==='heartbeat'?'heartbeat':'quick_ping',status:'COMPLETED'}],fault:null}
    runtime.reservedOwners=owner?[owner]:undefined
    runtime.heartbeatReady=true
    const wrapper=await openPage('heartbeat')
    try{
      await waitPage(wrapper,'.native-heartbeat-page')
      const component=wrapper.getComponent({name:'HeartbeatPage'})
      const vm=component.vm as unknown as {selectNativeDevice:(id:string)=>Promise<void>;selectNativeAddress:(id:string)=>void;nativeCanStart:boolean}
      await vm.selectNativeDevice('4')
      vm.selectNativeAddress('5')
      await flushPromises()
      const start=wrapper.findAll('button').find(button=>button.text()==='开始检测')!
      expect(start.element.disabled).toBe(!allowed)
      if(allowed){
        await start.trigger('click');await flushPromises()
        await vi.waitFor(()=>expect(runtime.heartbeatStartBody,wrapper.text()).toEqual({device_id:'4',address_id:'5'}))
        expect(countPath('/heartbeat/start')).toBe(1)
        expect(runtime.cycle?.active).toBe(true)
        expect(countPath('/unattended/stop')).toBe(0)
      }else expect(countPath('/heartbeat/start')).toBe(0)
      assertNoLegacy()
    }finally{wrapper.unmount()}
  })

  it.each([['NONE',true],['RETAINED_INDEPENDENT',true],['OWNED',false],[undefined,false]])(
    'starts only a verified independent Syslog owner during an active finite plan (%s)',async(ownership,allowed)=>{
      runtime.cycle={active:true,state:'WAITING',period_seconds:7,rounds_started:1,rounds_completed:1,last_results:[{owner:'quick_ping',status:'COMPLETED'}],
        fault:null,generation:7,local_stop_available:true,local_stop_pending:false,...(ownership?{syslog_ownership:ownership}:{})}
      runtime.reservedOwners=['quick_ping'];runtime.ownerStates.syslog='READY'
      const wrapper=await openPage('syslog')
      try{
        await waitPage(wrapper,'.native-syslog-page')
        await vi.waitFor(()=>expect(wrapper.text()).toContain('5514'))
        const start=wrapper.get('[data-testid="mature-syslog-start"]')
        expect(start.attributes('disabled')===undefined).toBe(allowed)
        if(allowed){
          await start.trigger('click')
          await vi.waitFor(()=>expect(countPath('/syslog/reopen')).toBe(1))
          expect(runtime.cycle?.active).toBe(true)
          expect(countPath('/unattended/stop')).toBe(0)
        }else expect(countPath('/syslog/reopen')).toBe(0)
        assertNoLegacy()
      }finally{wrapper.unmount()}
    })
  it.each([
    { ownership: 'OWNED', active: true },
    { ownership: 'RETAINED_INDEPENDENT', active: true },
    { ownership: 'OWNED', active: false },
  ])('stops the verified finite generation ($ownership Syslog, worker active $active) without closing the site', async ({ ownership, active }) => {
    runtime.aggregateAvailable=true
    runtime.cycle = { active, state: active ? 'WAITING' : 'FAILED', period_seconds: 7,
      rounds_started: active ? 1 : 0, rounds_completed: active ? 1 : 0,
      last_results: active ? [{ owner: 'quick_ping', status: 'COMPLETED' }] : [],
      fault: active ? null : 'WORKER_START_FAILED', generation: 7,
      local_stop_available: true, local_stop_pending: false, syslog_ownership: ownership,
    }
    runtime.reservedOwners=['quick_ping'];runtime.ownerStates.heartbeat='RUNNING'
    const wrapper=await openPage('heartbeat')
    try{
      const selector='[data-testid="v2-unattended-cycle-stop"]'
      await vi.waitFor(()=>expect(wrapper.find(selector).exists()).toBe(true))
      if (!active) expect(wrapper.text()).toContain('停止新轮次：续轮未启动')
      expect(wrapper.get('[data-testid="v2-cycle-syslog-ownership"]').text()).toContain(ownership==='OWNED'?'随计划停止并归档':'停止本计划不关闭它')
      await wrapper.get(selector).trigger('click')
      await vi.waitFor(()=>expect(wrapper.get(selector).text()).toContain('继续确认'))
      expect(wrapper.text()).toContain('其他已运行的独立业务不受影响')
      expect(wrapper.text()).toContain('本监测计划排空中')
      await wrapper.get(selector).trigger('click')
      await vi.waitFor(()=>expect(wrapper.find(selector).exists()).toBe(false))
      expect(runtime.finiteStopCalls).toEqual([7,7])
      expect(runtime.drainState).toBe('OPEN')
      expect(countPath('/unattended/stop')).toBe(0)
      assertNoLegacy()
    }finally{wrapper.unmount()}
  })

  it('keeps site drain available while an independent MR Mesh cycle owns its native worker', async () => {
    runtime.aggregateAvailable = true
    runtime.reservedOwners = []
    runtime.mrMeshCycle = {
      cycle_id: 'b'.repeat(32), active: true, state: 'waiting', period_seconds: 30,
      target: { device_id: 4, address_id: 5, role: 'PRIMARY', address: '192.0.2.10' },
      rounds_started: 1, rounds_completed: 1, failure_reason: null, last: null,
    }
    runtime.stopResults = ['DRAIN_PENDING', 'DRAINED']
    const wrapper = await openPage('heartbeat')
    try {
      await waitPage(wrapper, '.native-heartbeat-page')
      const stop = wrapper.get('[data-testid="v2-unattended-stop"]')
      await vi.waitFor(() => expect(stop.attributes('disabled')).toBeUndefined())
      expect(wrapper.find('[data-testid="v2-unattended-cycle-stop"]').exists()).toBe(false)
      const configure = wrapper.get('.ground-plan').get('button')
      expect(configure.text()).toBe('统一采集配置')
      expect(configure.attributes('disabled')).toBeUndefined()
      await stop.trigger('click')
      await vi.waitFor(() => expect(stop.text()).toBe('继续确认排空'))
      await stop.trigger('click')
      await vi.waitFor(() => expect(stop.attributes('disabled')).toBeDefined())
      expect(countPath('/unattended/stop')).toBe(2)
      expect(countPath('/unattended/cycle/stop')).toBe(0)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  })

  it('stops only the exact Syslog-only Ground run without closing site or inventing a finite cycle',async()=>{
    runtime.groundSyslog={run_id:10,session_id:11,state:'STOP_AVAILABLE'}
    const wrapper=await openPage('heartbeat')
    try{
      const selector='[data-testid="v2-ground-syslog-stop"]'
      await vi.waitFor(()=>expect(wrapper.find(selector).exists()).toBe(true))
      expect(wrapper.find('[data-testid="v2-unattended-cycle"]').exists()).toBe(false)
      await wrapper.get(selector).trigger('click')
      await vi.waitFor(()=>expect(wrapper.get(selector).text()).toContain('继续确认'))
      expect(wrapper.get('[data-testid="v2-ground-syslog-run"]').text()).toContain('原始数据归档尚未确认')
      await wrapper.get(selector).trigger('click')
      await vi.waitFor(()=>expect(wrapper.find(selector).exists()).toBe(false))
      expect(wrapper.get('[data-testid="v2-ground-syslog-run"]').text()).toContain('已停止并确认归档')
      expect(runtime.groundSyslogStops).toBe(2)
      expect(countPath('/unattended/stop')).toBe(0)
      assertNoLegacy()
    }finally{wrapper.unmount()}
  })

  it('saves, reads and starts the exact AC backup in Ground and retries only its cycle stop', async () => {
    runtime.acPlanMode = true
    runtime.planCapability = true
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValue(undefined as never)
    runtime.aggregateAvailable = true
    const wrapper = await openPage('heartbeat')
    try {
      await vi.waitFor(() => expect(wrapper.find('.ground-plan').exists()).toBe(true))
      const plan = wrapper.get('.ground-plan')
      await plan.findAll('button').find(button => button.text() === '统一采集配置')!.trigger('click')
      await vi.waitFor(() => expect(wrapper.find('[data-testid="ground-saved-plan"]').exists()).toBe(true))
      const [deviceSelect, addressSelect] = wrapper.getComponent({name:'GroundNativeStartPlan'}).findAllComponents({name:'ElSelect'})
      const add = plan.get('[data-testid="ground-plan-add-ac"]')
      deviceSelect.vm.$emit('update:modelValue', '4')
      await flushPromises()
      expect(add.attributes('disabled')).toBeDefined()
      deviceSelect.vm.$emit('update:modelValue', '19')
      await flushPromises()
      addressSelect.vm.$emit('update:modelValue', '21')
      await flushPromises()
      expect(add.attributes('disabled')).toBeUndefined()
      await add.trigger('click')
      expect(add.attributes('disabled')).toBeDefined()
      expect(plan.text()).toContain('Ground AC · 备 192.0.2.81')
      const chosen = {device_id:'19', address_id:'21', role:'BACKUP', address:'192.0.2.81'}
      expect(plan.get('[data-testid="ground-plan-save"]').attributes('disabled')).toBeUndefined()
      await plan.get('[data-testid="ground-plan-save"]').trigger('click')
      await vi.waitFor(() => expect(runtime.savedPutBody).toMatchObject({plan:{ac_resource_targets:[chosen]}}))
      await flushPromises()
      expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
      expect(countPath('/unattended/start')).toBe(0)
      await plan.get('[data-testid="ground-plan-load"]').trigger('click')
      await flushPromises()
      await plan.get('[data-testid="ground-plan-start"]').trigger('click')
      await vi.waitFor(() => expect(runtime.planBody).toEqual({
        quick_ping_targets: [], heartbeat_targets: [], mr_mesh_targets: [], syslog: false, syslog_revision: null,
        ac_resource_targets: [{device_id:'19', address_id:'21', role:'BACKUP', address:'192.0.2.81'}], period_seconds: 5,
      }))
      const stop = '[data-testid="v2-unattended-cycle-stop"]'
      await vi.waitFor(() => expect(wrapper.find(stop).exists()).toBe(true))
      expect(wrapper.get('[data-testid="v2-unattended-cycle"]').text()).toContain('轮次已完成')
      await wrapper.get(stop).trigger('click')
      await vi.waitFor(() => expect(wrapper.get(stop).text()).toBe('继续确认本计划排空'))
      await wrapper.get(stop).trigger('click')
      await vi.waitFor(() => expect(wrapper.find(stop).exists()).toBe(false))
      expect(runtime.finiteStopCalls).toEqual([21, 21])
      expect(runtime.savedPutBody).toMatchObject({plan:{ac_resource_targets:[chosen]}})
      expect(countPath('/unattended/stop')).toBe(0)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  })

  it('explicitly saves a first complete plan then reads it after reopening without starting any collection',async()=>{
    runtime.planCapability=true;runtime.aggregateAvailable=true
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValue(undefined as never)
    let wrapper=await openPage('heartbeat')
    try{
      await vi.waitFor(()=>expect(wrapper.find('.ground-plan').exists()).toBe(true))
      await wrapper.get('.ground-plan').findAll('button').find(button=>button.text()==='统一采集配置')!.trigger('click')
      await vi.waitFor(()=>expect(wrapper.find('[data-testid="ground-saved-plan"]').exists()).toBe(true))
      expect(wrapper.get('[data-testid="ground-saved-plan"]').text()).toContain('当前没有已保存方案')
      expect(wrapper.get('[data-testid="ground-plan-save"]').attributes('disabled')).toBeDefined()
      const selector=wrapper.getComponent({name:'GroundNativeStartPlan'})
      selector.findComponent({name:'ElSelect'}).vm.$emit('update:modelValue','4')
      await flushPromises()
      await wrapper.get('.ground-plan').findAll('button').find(button=>button.text()==='加入快速 Ping')!.trigger('click')
      await wrapper.get('.ground-plan').findAll('button').find(button=>button.text()==='加入 Heartbeat')!.trigger('click')
      await wrapper.get('[data-testid="ground-plan-period"]').setValue('12')
      await wrapper.get('[data-testid="ground-plan-save"]').trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('采集方案已保存并确认回读'))
      expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
      expect(runtime.savedPutBody).toEqual({plan:{quick_ping_targets:[{device_id:'4',address_id:'5'}],heartbeat_targets:[{device_id:'4',address_id:'5'}],mr_mesh_targets:[],syslog:false,period_seconds:12},expected_revision:null,syslog_revision:null})
      expect(countPath('/unattended/start')).toBe(0)
      wrapper.unmount()
      wrapper=await openPage('heartbeat')
      await vi.waitFor(()=>expect(wrapper.find('.ground-plan').exists()).toBe(true))
      await wrapper.get('.ground-plan').findAll('button').find(button=>button.text()==='统一采集配置')!.trigger('click')
      await vi.waitFor(()=>expect(wrapper.get('[data-testid="ground-plan-load"]').attributes('disabled')).toBeUndefined())
      await wrapper.get('[data-testid="ground-plan-load"]').trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('已读取保存方案'))
      expect(wrapper.get('.ground-plan').text()).toContain('快速 Ping（1/64）')
      expect(wrapper.get('.ground-plan').text()).toContain('Heartbeat（1/64）')
      expect(wrapper.get('[data-testid="ground-plan-period"]').element).toHaveProperty('value','12')
      expect(countPath('/unattended/start')).toBe(0)
      const previous=runtime.savedPlan!.plan as Record<string,unknown>
      runtime.savedPlan={...runtime.savedPlan,plan:{...previous,heartbeat_targets:[{device_id:4,address_id:5,state:'UNAVAILABLE',device_name:'待核实设备',role:null,address:null,reason:'RETIRED'}]}}
      await wrapper.get('[data-testid="ground-plan-load"]').trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('1 个目标未通过当前局点核实'))
      expect(wrapper.get('[data-testid="ground-plan-start"]').attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-testid="ground-plan-save"]').attributes('disabled')).toBeDefined()
      expect(countPath('/unattended/start')).toBe(0)
      assertNoLegacy()
    }finally{wrapper.unmount()}
  })

  it('saves and reloads ordered switch endpoints, blocks stale selections and starts only on click', async () => {
    runtime.planCapability=true;runtime.aggregateAvailable=true;runtime.switchPlanMode=true
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValue(undefined as never)
    const wrapper=await openPage('heartbeat')
    const load='[data-testid="ground-plan-load"]', save='[data-testid="ground-plan-save"]', start='[data-testid="ground-plan-start"]'
    try {
      await vi.waitFor(()=>expect(wrapper.find('.ground-plan').exists()).toBe(true))
      const button=(label:string)=>wrapper.get('.ground-plan').findAll('button').find(row=>row.text()===label)!
      await button('统一采集配置').trigger('click')
      await vi.waitFor(()=>expect(wrapper.find(save).exists()).toBe(true))
      wrapper.getComponent({name:'GroundNativeStartPlan'}).findComponent({name:'ElSelect'}).vm.$emit('update:modelValue','4')
      await flushPromises()
      await button('加入交换机端口库存').trigger('click')
      await button('加入交换机 LLDP').trigger('click')
      const endpoint={device_id:'4',address_id:'5',role:'PRIMARY',address:'192.0.2.10'}
      const switchTargets=[{...endpoint,operation:'SWITCH_PORT_INVENTORY'},{...endpoint,operation:'SWITCH_LLDP'}]
      await wrapper.get(save).trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('采集方案已保存并确认回读'))
      expect(runtime.savedPutBody).toMatchObject({plan:{switch_targets:switchTargets}})
      expect(countPath('/unattended/start')).toBe(0)

      const saved=runtime.savedPlan!, plan=saved.plan as {switch_targets:Array<Record<string,unknown>>}
      runtime.savedPlan={...saved,plan:{...plan,switch_targets:plan.switch_targets.map(row=>({...row,state:'UNAVAILABLE',reason:'ADDRESS_CHANGED'}))}}
      await wrapper.get(load).trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('2 个目标未通过当前局点核实'))
      expect(wrapper.text()).toContain('主 192.0.2.10 · 地址未核实')
      expect(wrapper.get(start).attributes('disabled')).toBeDefined()
      expect(wrapper.get(save).attributes('disabled')).toBeDefined()
      expect(countPath('/unattended/start')).toBe(0)

      runtime.savedPlan=saved
      await wrapper.get(load).trigger('click')
      await vi.waitFor(()=>expect(wrapper.get(start).attributes('disabled')).toBeUndefined())
      expect(countPath('/unattended/start')).toBe(0)
      await wrapper.get(start).trigger('click')
      await vi.waitFor(()=>expect(runtime.planBody).toMatchObject({switch_targets:switchTargets}))
      expect(countPath('/unattended/start')).toBe(1)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  })

  it.each([
    { field:'fit_ap_optical_targets', button:'optical', deviceId:fitApDevice.device_id, addressId:'51', period:1,
      reason:'AC_ASSIGNMENT_CHANGED', label:'FIT-AP 光衰', expected:{ device_id:fitApDevice.device_id, address_id:'51',
        ac_id:'19', ac_address_id:'21', role:'BACKUP', address:'192.0.2.51', ac_address:'192.0.2.81' } },
    { field:'ac_mesh_targets', button:'ac-mesh', deviceId:'19', addressId:'21', period:5,
      reason:'ADDRESS_CHANGED', label:'AC Mesh-Link', expected:{ device_id:'19', address_id:'21', role:'BACKUP', address:'192.0.2.81' } },
  ])('reopens a saved $field plan, rejects changed endpoints and stops only the exact cycle', async test => {
    runtime.planCapability=true;runtime.aggregateAvailable=true;runtime.acPlanMode=true;runtime.opticalPlanMode=true
    vi.spyOn(ElMessageBox,'confirm').mockResolvedValue(undefined as never)
    let wrapper=await openPage('heartbeat')
    const load='[data-testid="ground-plan-load"]', save='[data-testid="ground-plan-save"]', start='[data-testid="ground-plan-start"]'
    const add='[data-testid="ground-plan-add-'+test.button+'"]', stop='[data-testid="v2-unattended-cycle-stop"]'
    const button=(label:string)=>wrapper.get('.ground-plan').findAll('button').find(row=>row.text()===label)!
    async function configure() {
      await vi.waitFor(()=>expect(wrapper.find('.ground-plan').exists()).toBe(true))
      await button('统一采集配置').trigger('click')
      await vi.waitFor(()=>expect(wrapper.find(save).exists()).toBe(true))
    }
    try {
      await configure()
      const [deviceSelect,addressSelect]=wrapper.getComponent({name:'GroundNativeStartPlan'}).findAllComponents({name:'ElSelect'})
      async function selectTarget() {
        deviceSelect.vm.$emit('update:modelValue', test.deviceId)
        await flushPromises()
        addressSelect.vm.$emit('update:modelValue', test.addressId)
        await flushPromises()
      }
      runtime.ambiguousControllerAddress = true
      await selectTarget()
      expect(wrapper.get(add).attributes('disabled')).toBeDefined()
      expect(wrapper.get(start).attributes('disabled')).toBeDefined()
      if (test.button === 'optical') expect(wrapper.text()).toContain('AC 归属或同角色管理地址未核实')
      runtime.ambiguousControllerAddress = false
      deviceSelect.vm.$emit('update:modelValue', '')
      await flushPromises()
      await selectTarget()
      expect(wrapper.get(add).attributes('disabled')).toBeUndefined()
      await wrapper.get(add).trigger('click')
      expect(wrapper.get(add).attributes('disabled')).toBeDefined()
      expect(button('加入快速 Ping').attributes('disabled')).toBeUndefined()
      await wrapper.get('[data-testid="ground-plan-period"]').setValue('1')
      expect(wrapper.get(start).attributes('disabled')).toBeDefined()
      expect(wrapper.get(save).attributes('disabled') === undefined).toBe(test.period === 1)
      await wrapper.get('[data-testid="ground-plan-period"]').setValue(String(test.period))
      await wrapper.get(save).trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('采集方案已保存并确认回读'))
      expect(runtime.savedPutBody).toEqual({plan:{quick_ping_targets:[],heartbeat_targets:[],mr_mesh_targets:[],
        [test.field]:[test.expected],syslog:false,period_seconds:test.period},expected_revision:null,syslog_revision:null})
      expect(countPath('/unattended/start')).toBe(0)

      wrapper.unmount()
      wrapper=await openPage('heartbeat')
      await configure()
      const saved=runtime.savedPlan!, plan=saved.plan as Record<string,Array<Record<string,unknown>>>
      runtime.savedPlan={...saved,plan:{...plan,[test.field]:plan[test.field]!.map(row=>({...row,state:'UNAVAILABLE',reason:test.reason}))}}
      await wrapper.get(load).trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('1 个目标未通过当前局点核实'))
      expect(wrapper.get(start).attributes('disabled')).toBeDefined()
      expect(wrapper.get(save).attributes('disabled')).toBeDefined()

      runtime.savedPlan=saved
      await wrapper.get(load).trigger('click')
      await vi.waitFor(()=>expect(wrapper.get(start).attributes('disabled')).toBeUndefined())
      expect(wrapper.get('.ground-plan').text()).toContain(test.expected.address)
      expect(countPath('/unattended/start')).toBe(0)
      await wrapper.get(start).trigger('click')
      await vi.waitFor(()=>expect(wrapper.find(stop).exists()).toBe(true))
      expect(runtime.planBody).toEqual({quick_ping_targets:[],heartbeat_targets:[],mr_mesh_targets:[],[test.field]:[test.expected],
        syslog:false,syslog_revision:null,period_seconds:test.period})
      const outcome = test.button === 'ac-mesh' ? '等待首轮采集结果' : '轮次已完成'
      expect(wrapper.get('[data-testid="v2-unattended-cycle"]').text()).toContain(test.label+' · '+outcome)
      await wrapper.get(stop).trigger('click')
      await vi.waitFor(()=>expect(wrapper.get(stop).text()).toContain('继续确认本计划排空'))
      await wrapper.get(stop).trigger('click')
      await vi.waitFor(()=>expect(wrapper.find(stop).exists()).toBe(false))
      expect(runtime.finiteStopCalls).toEqual([22,22])
      expect(countPath('/unattended/stop')).toBe(0)
      expect(countPath('/unattended/start')).toBe(1)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  })

  it('saves disjoint optical, AC Mesh, probe and Syslog owners as one plan and drains its failed round', async () => {
    runtime.planCapability = true
    runtime.aggregateAvailable = true
    runtime.acPlanMode = true
    runtime.opticalPlanMode = true
    runtime.mixedPlanMode = true
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue(undefined as never)
    const wrapper = await openPage('heartbeat')
    const start = '[data-testid="ground-plan-start"]', save = '[data-testid="ground-plan-save"]'
    const stop = '[data-testid="v2-unattended-cycle-stop"]', cycle = '[data-testid="v2-unattended-cycle"]'
    const mesh = '[data-testid="ground-plan-add-ac-mesh"]', period = '[data-testid="ground-plan-period"]'
    try {
      await vi.waitFor(() => expect(wrapper.find('.ground-plan').exists()).toBe(true))
      const plan = wrapper.getComponent({name:'GroundNativeStartPlan'})
      const button = (label: string) => plan.findAll('button').find(row => row.text() === label)!
      await button('统一采集配置').trigger('click')
      await vi.waitFor(() => expect(plan.find(save).exists()).toBe(true))
      const [deviceSelect, addressSelect] = plan.findAllComponents({name:'ElSelect'})
      async function select(deviceId: string, addressId: string) {
        deviceSelect.vm.$emit('update:modelValue', deviceId)
        await flushPromises()
        addressSelect.vm.$emit('update:modelValue', addressId)
        await flushPromises()
      }
      await select(fitApDevice.device_id, '51')
      await plan.get('[data-testid="ground-plan-add-optical"]').trigger('click')
      await select('19', '20')
      await plan.get(mesh).trigger('click')
      expect(plan.text()).toContain('AC Mesh-Link 与 轨旁 FIT-AP 光衰前置 AC 共用设备 19')
      expect(plan.get(save).attributes('disabled')).toBeDefined()
      expect(plan.get(start).attributes('disabled')).toBeDefined()
      expect(countPath('/unattended/start')).toBe(0)
      plan.findAllComponents({name:'ElTag'}).find(tag => tag.text() === 'Ground AC · 主 192.0.2.90')!.vm.$emit('close')
      await nextTick()
      await select('29', '30')
      await plan.get(mesh).trigger('click')
      await select('4', '5')
      await button('加入快速 Ping').trigger('click')
      await button('加入 Heartbeat').trigger('click')
      await plan.findAll('label').find(label => label.text() === '同时启动 Syslog')!.get('input').setValue(true)
      expect(plan.get(period).attributes('min')).toBe('5')
      expect(plan.get(start).attributes('disabled')).toBeDefined()
      await plan.get(save).trigger('click')
      await vi.waitFor(() => expect(plan.text()).toContain('采集方案已保存并确认回读'))
      const expected = {
        quick_ping_targets:[{device_id:'4',address_id:'5'}], heartbeat_targets:[{device_id:'4',address_id:'5'}], mr_mesh_targets:[],
        fit_ap_optical_targets:[{device_id:fitApDevice.device_id, address_id:'51', role:'BACKUP', address:'192.0.2.51',
          ac_id:'19', ac_address_id:'21', ac_address:'192.0.2.81'}],
        ac_mesh_targets:[{device_id:'29', address_id:'30', role:'PRIMARY', address:'192.0.2.92'}],
        syslog:true, period_seconds:5,
      }
      expect(runtime.savedPutBody).toEqual({plan:expected,expected_revision:null,syslog_revision:listener.revision})
      await plan.get(period).setValue('6')
      expect(plan.get(start).attributes('disabled')).toBeDefined()
      await plan.get('[data-testid="ground-plan-load"]').trigger('click')
      await vi.waitFor(() => expect(plan.get(start).attributes('disabled')).toBeUndefined())
      expect(countPath('/unattended/start')).toBe(0)
      await plan.get(start).trigger('click')
      await vi.waitFor(() => expect(wrapper.find(stop).exists()).toBe(true))
      expect(runtime.planBody).toEqual({...expected,syslog_revision:listener.revision})
      expect(wrapper.get('[data-testid="v2-cycle-sources"]').text()).toBe('快速 Ping、Heartbeat、FIT-AP 光衰、AC Mesh-Link、Syslog')
      expect(plan.text()).toContain('AC Mesh-Link · 部分启动或完成')
      expect(wrapper.get(cycle).get('[data-cycle-owner="fit_ap_optical"]').text()).toBe('FIT-AP 光衰 · 轮次已完成')
      expect(wrapper.get(cycle).get('[data-cycle-owner="ac_mesh_link"]').text()).toContain('批次未完整结束')
      expect(wrapper.get('[data-testid="v2-cycle-syslog-ownership"]').text()).toContain('独立 Syslog 已在接收')
      const evidence = '[data-testid="v2-unattended-history-feedback"]'
      await vi.waitFor(() => expect(wrapper.get(evidence).text()).toContain('AC Mesh-Link · 仅原始数据 · 仅保留原始数据'))
      await wrapper.get(stop).trigger('click')
      await vi.waitFor(() => expect(wrapper.get(stop).text()).toBe('继续确认本计划排空'))
      expect(wrapper.get(cycle).text()).toContain('停止并排空中')
      await wrapper.get(stop).trigger('click')
      await vi.waitFor(() => expect(wrapper.find(stop).exists()).toBe(false))
      await vi.waitFor(() => expect(wrapper.get(evidence).text()).toContain('FIT-AP 光衰 · 已完成 · 事实已观测 · 事实 1'))
      expect(runtime.finiteStopCalls).toEqual([23,23])
      expect(countPath('/unattended/start')).toBe(1)
      expect(countPath('/unattended/stop')).toBe(0)
      expect(countPath('/syslog/stop')).toBe(0)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  })

  it('shows persisted Heartbeat, Syslog and AC resource task outcomes returned by the formal V2 Tasks caller', async () => {
    runtime.taskRuns = [
      { owner: 'heartbeat', identity_origin: 'HOST_BOUND_RUN', run_id: 7, session_id: null, tasks_binding: 'READ', tasks: [
        { task_id: 8, session_id: 9, operation: 'HEARTBEAT', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1 },
      ] },
      { owner: 'syslog', identity_origin: 'HOST_BOUND_RUN', run_id: 10, session_id: 11, tasks_binding: 'READ', tasks: [
        { task_id: 12, session_id: 11, operation: 'SYSLOG', state: 'RAW_ONLY', outcome: 'RAW_ONLY', fact_count: 3 },
        { task_id: 13, session_id: 11, operation: 'SYSLOG', state: 'DRAIN_UNCONFIRMED', outcome: 'DRAIN_UNCONFIRMED', fact_count: 2 },
      ] },
      { owner: 'ac_fit_ap_resources', identity_origin: 'HOST_BOUND_SESSION', run_id: null, session_id: 15, tasks_binding: 'READ', tasks: [
        { task_id: 14, session_id: 15, operation: 'AC_FIT_AP_RESOURCES', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1 },
      ] },
      { owner: 'switch_lldp', identity_origin: 'HOST_BOUND_SESSION', run_id: null, session_id: 17, tasks_binding: 'READ', tasks: [
        { task_id: 16, session_id: 17, operation: 'SWITCH_LLDP', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1 },
      ] },
      { owner: 'switch_port_inventory', identity_origin: 'HOST_BOUND_SESSION', run_id: null, session_id: 19, tasks_binding: 'READ', tasks: [
        { task_id: 18, session_id: 19, operation: 'SWITCH_PORT_INVENTORY', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 2 },
      ] },
    ]
    const wrapper = await openPage('heartbeat')
    try {
      await vi.waitFor(() => expect(wrapper.find('[data-testid="v2-unattended-history-feedback"]').exists()).toBe(true))
      expect(wrapper.get('[data-testid="v2-unattended-history-feedback"]').text()).toContain('Heartbeat · 已完成 · 事实已观测 · 事实 1')
      expect(wrapper.get('[data-testid="v2-unattended-history-feedback"]').text()).toContain('Syslog · 仅原始数据 · 仅保留原始数据 · 已确认 Raw（Facts 未确认） 3')
      expect(wrapper.get('[data-testid="v2-unattended-history-feedback"]').text()).toContain('Syslog · 停止未确认 · 停止未确认 · 已确认 Raw（Facts 未确认） 2')
      expect(wrapper.get('[data-testid="v2-unattended-history-feedback"]').text()).toContain('AC/FIT-AP 资源 · 已完成 · 事实已观测 · 事实 1')
      expect(wrapper.get('[data-testid="v2-unattended-history-feedback"]').text()).toContain('交换机 LLDP · 已完成 · 事实已观测 · 事实 1')
      expect(wrapper.get('[data-testid="v2-unattended-history-feedback"]').text()).toContain('交换机端口 · 已完成 · 事实已观测 · 事实 2')
      const owners = wrapper.get('[data-testid="v2-unattended-owner-status"]')
      expect(owners.get('[data-owner="syslog"]').text()).toContain('Syslog · 运行中')
      expect(owners.get('[data-owner="switch_lldp"]').text()).toContain('交换机 LLDP · 待启动')
      expect(wrapper.text()).toContain('尚不支持全部业务一次启动')
      expect(wrapper.get('[data-testid="v2-unattended-history-feedback"]').text()).not.toContain('Task ')

    } finally { wrapper.unmount() }
  })

  it('shows direct and batch Quick Ping task evidence in the formal Ground entry', async () => {
    runtime.quickPingTask = { task_id: 21, session_id: 22, persisted_state: 'COMPLETED', fact_evidence: 'VERIFIED', verified_facts: 3 }
    runtime.quickPingBatchTasks = [{ task_id: 23, session_id: 24, operation: 'QUICK_PING', state: 'COMPLETED', native_outcome: 'COMPLETED', fact_count: 3, individual_cancel_available: false }]
    const wrapper = await openPage('quick-ping')
    try {
      const feedback = '[data-testid=\"v2-unattended-history-feedback\"]'
      await vi.waitFor(() => expect(wrapper.find(feedback).exists()).toBe(true))
      const text = wrapper.get(feedback).text()
      expect(text.match(/快速 Ping · 已完成 · 事实已观测 · 事实 3/g)).toHaveLength(2)
    } finally { wrapper.unmount() }
  })

  it.each([['PARTIAL','部分启动或完成'],['RETAINED','保留正在运行的原采集任务（未重新监听）'],['RETAINED_PARTIAL','保留部分可用的原采集任务（未重新监听）']])('starts selected addresses and displays actual Syslog result %s without another listener start', async (syslogResult,label) => {
    runtime.aggregateAvailable=true;runtime.syslogStartResult=syslogResult
    let release!:()=>void
    runtime.startGate=new Promise<void>(resolve=>{release=resolve})
    const wrapper=await openPage('heartbeat')
    try {
      await vi.waitFor(()=>expect(wrapper.find('.ground-plan').exists()).toBe(true))
      const plan=wrapper.get('.ground-plan')
      await plan.findAll('button').find(button=>button.text()==='统一采集配置')!.trigger('click')
      await flushPromises()
      const selector=wrapper.getComponent({name:'GroundNativeStartPlan'})
      selector.findComponent({name:'ElSelect'}).vm.$emit('update:modelValue','4')
      await flushPromises()
      expect(plan.text()).toContain('5514')
      await plan.findAll('button').find(button=>button.text()==='加入快速 Ping')!.trigger('click')
      await plan.findAll('button').find(button=>button.text()==='加入 Heartbeat')!.trigger('click')
      await plan.get('input[type="checkbox"]').setValue(true)
      expect(plan.text()).toContain('已登记检测设备 · 主 192.0.2.10')
      await plan.get('[data-testid="ground-plan-period"]').setValue('7')
      await plan.get('[data-testid="ground-plan-start"]').trigger('click')
      await vi.waitFor(()=>expect(runtime.planBody).toEqual({quick_ping_targets:[{device_id:'4',address_id:'5'}],
        heartbeat_targets:[{device_id:'4',address_id:'5'}],mr_mesh_targets:[],syslog:true,syslog_revision:listener.revision,period_seconds:7}))
      expect(wrapper.get('[data-testid="v2-unattended-stop"]').attributes('disabled')).toBeUndefined()
      expect(countPath('/unattended/start')).toBe(1)
      expect(countPath('/heartbeat/start')).toBe(0)
      expect(countPath('/syslog/reopen')).toBe(0)
      release();await flushPromises()
      expect(plan.text()).toContain('Syslog · '+label)
      await vi.waitFor(()=>expect(wrapper.get('[data-testid="v2-unattended-cycle"]').text()).toContain('已结束 1 轮'))
      expect(wrapper.get('[data-testid="v2-unattended-cycle"]').text()).toContain('快速 Ping · 轮次已完成')
      expect(wrapper.get('[data-testid="v2-heartbeat-batch"]').text()).toContain('主 192.0.2.10 · 已结束部分窗口')
      expect(wrapper.get('[data-testid="v2-heartbeat-batch"]').text()).toContain('未观测槽位 15')
      await vi.waitFor(()=>expect(wrapper.get('[data-testid="ground-live-count"]').text()).toContain('已观测 2 条 · 未收到回复 1 条'))
      expect(wrapper.get('[data-testid="ground-live-events"]').text()).toContain('未观察到恢复')
      expect(wrapper.get('[data-testid="ground-live-events"]').text()).toContain('192.0.2.10')
      expect(wrapper.find('[data-testid="committed-chart"]').exists()).toBe(true)
      await vi.waitFor(()=>expect(wrapper.get('[data-testid="ground-live-address-group"]').text()).toContain('192.0.2.10'))
      expect(wrapper.get('[data-testid="ground-live-address-group"]').text()).toContain('Heartbeat')
      expect(wrapper.get('[data-testid="ground-live-address-group"]').text()).toContain('本来源暂不可读，未显示观测值')
      expect(wrapper.get('[data-testid="ground-live-address-group"]').text()).toContain('丢包率 50.0%')


      expect(wrapper.get('[data-testid="v2-unattended-stop"]').attributes('disabled')).toBeUndefined()
      expect(plan.get('[data-testid="ground-plan-start"]').attributes('disabled')).toBeDefined()
      assertNoLegacy()
    } finally { release();wrapper.unmount() }
  })

  it.each([true,false])('independent plan source remains usable when other read fails (catalog failure: %s)', async (catalogFailure) => {
    runtime.aggregateAvailable=true
    runtime.failCatalog=catalogFailure;runtime.failListener=!catalogFailure
    const wrapper=await openPage('heartbeat')
    try{
      await vi.waitFor(()=>expect(wrapper.find('.ground-plan').exists()).toBe(true))
      const plan=wrapper.get('.ground-plan')
      await plan.findAll('button').find(button=>button.text()==='统一采集配置')!.trigger('click')
      if(catalogFailure){
        await vi.waitFor(()=>expect(plan.text()).toContain('设备目录读取失败'))
        expect(plan.text()).toContain('5514')
        await plan.get('input[type="checkbox"]').setValue(true)
      }else{
        await vi.waitFor(()=>expect(plan.text()).toContain('Syslog 配置未能读取'))
        const selector=wrapper.getComponent({name:'GroundNativeStartPlan'})
        selector.findComponent({name:'ElSelect'}).vm.$emit('update:modelValue','4')
        await flushPromises()
        await plan.findAll('button').find(button=>button.text()==='加入快速 Ping')!.trigger('click')
        expect(plan.text()).toContain('已登记检测设备 · 主 192.0.2.10')
      }
      const start=plan.get('[data-testid="ground-plan-start"]')
      expect(start.attributes('disabled')).toBeUndefined()
      await start.trigger('click')
      await vi.waitFor(()=>expect(runtime.planBody).toEqual(catalogFailure
        ? {quick_ping_targets:[],heartbeat_targets:[],mr_mesh_targets:[],syslog:true,syslog_revision:listener.revision}
        : {quick_ping_targets:[{device_id:'4',address_id:'5'}],heartbeat_targets:[],mr_mesh_targets:[],syslog:false,syslog_revision:null,period_seconds:5}))
      assertNoLegacy()
    }finally{wrapper.unmount()}
  })

  it('starts explicitly selected Syslog while the unrelated device directory is still waiting',async()=>{
    runtime.aggregateAvailable=true
    let release!:()=>void
    runtime.catalogGate=new Promise<void>(resolve=>release=resolve)
    const wrapper=await openPage('heartbeat')
    try{
      await vi.waitFor(()=>expect(wrapper.find('.ground-plan').exists()).toBe(true))
      const plan=wrapper.get('.ground-plan')
      await plan.findAll('button').find(button=>button.text()==='统一采集配置')!.trigger('click')
      await vi.waitFor(()=>expect(plan.text()).toContain('5514'))
      await plan.get('input[type="checkbox"]').setValue(true)
      const start=plan.get('[data-testid="ground-plan-start"]')
      expect(start.attributes('disabled')).toBeUndefined()
      await start.trigger('click')
      await vi.waitFor(()=>expect(runtime.planBody).toEqual({quick_ping_targets:[],heartbeat_targets:[],mr_mesh_targets:[],syslog:true,syslog_revision:listener.revision}))
      assertNoLegacy()
    }finally{release();wrapper.unmount()}
  })

  it('explicitly hand-selects a station subtree across pages, checks exact address roles, then starts only reviewed targets',async()=>{
    runtime.aggregateAvailable=true;runtime.batchMode=true
    const wrapper=await openPage('heartbeat')
    try{
      await vi.waitFor(()=>expect(wrapper.find('.ground-plan').exists()).toBe(true))
      const plan=wrapper.get('.ground-plan')
      await plan.findAll('button').find(button=>button.text()==='统一采集配置')!.trigger('click')
      await plan.get('[data-testid="ground-batch-toggle"]').trigger('click')
      const query=plan.get('[data-testid="ground-batch-query"]')
      expect(query.attributes('disabled')).toBeDefined()
      await vi.waitFor(()=>expect(plan.get('[data-testid="ground-batch-org"]').text()).toContain('仁和站'))
      await plan.get('[data-testid="ground-batch-org"]').setValue('15')
      await query.trigger('click')
      await vi.waitFor(()=>expect(plan.find('[data-testid="ground-batch-device-4"]').exists()).toBe(true))
      expect((plan.get('[data-testid="ground-batch-device-4"]').element as HTMLInputElement).checked).toBe(false)
      expect(plan.get('[data-testid="ground-batch-device-6"]').attributes('disabled')).toBeDefined()
      await plan.get('[data-testid="ground-batch-device-4"]').setValue(true)
      await plan.get('[data-testid="ground-batch-device-7"]').setValue(true)
      await plan.get('[data-testid="ground-batch-next"]').trigger('click')
      await vi.waitFor(()=>expect(plan.find('[data-testid="ground-batch-device-8"]').exists()).toBe(true))
      await plan.get('[data-testid="ground-batch-device-8"]').setValue(true)
      await plan.get('[data-testid="ground-batch-device-9"]').setValue(true)
      await plan.get('[data-testid="ground-batch-device-10"]').setValue(true)
      const preview=plan.get('[data-testid="ground-batch-preview"]')
      expect(preview.attributes('disabled')).toBeDefined()
      await plan.get('[data-testid="ground-batch-role"]').setValue('both')
      await plan.get('[data-testid="ground-batch-operation"]').setValue('both')
      await preview.trigger('click')
      await vi.waitFor(()=>expect(plan.get('[data-testid="ground-batch-reviewed"]').text()).toContain('核实 5 个地址 · 跳过 5 项'))
      expect(plan.text()).toContain('未登记该角色地址')
      expect(plan.text()).toContain('地址已变更、重复或未核实')
      expect(plan.text()).toContain('当前原生采集目标未通过核对')
      expect(runtime.planBody).toBeUndefined()
      expect(countPath('/unattended/start')).toBe(0)
      await plan.get('[data-testid="ground-batch-role"]').setValue('PRIMARY')
      expect(plan.find('[data-testid="ground-batch-add"]').exists()).toBe(false)
      await plan.get('[data-testid="ground-batch-role"]').setValue('both')
      await preview.trigger('click')
      await vi.waitFor(()=>expect(plan.get('[data-testid="ground-batch-reviewed"]').text()).toContain('核实 5 个地址 · 跳过 5 项'))
      await plan.get('[data-testid="ground-batch-add"]').trigger('click')
      expect(plan.text()).toContain('快速 Ping（5/64）')
      expect(plan.text()).toContain('Heartbeat（5/64）')
      expect(countPath('/unattended/start')).toBe(0)
      await plan.get('[data-testid="ground-plan-start"]').trigger('click')
      const expected=[{device_id:'4',address_id:'5'},{device_id:'4',address_id:'41'},{device_id:'7',address_id:'70'},
        {device_id:'9',address_id:'90'},{device_id:'9',address_id:'91'}]
      await vi.waitFor(()=>expect(runtime.planBody).toEqual({quick_ping_targets:expected,heartbeat_targets:expected,mr_mesh_targets:[],
        syslog:false,syslog_revision:null,period_seconds:5}))
      assertNoLegacy()
    }finally{wrapper.unmount()}
  })

  it('allows immediate Stop and repeated drain confirmation while unrelated task evidence is still waiting',async()=>{
    let release!:()=>void
    runtime.taskGate=new Promise<void>(resolve=>release=resolve)
    runtime.stopResults=['DRAIN_PENDING','DRAINED']
    const wrapper=await openPage('heartbeat')
    try{
      await vi.waitFor(()=>expect(wrapper.find('[data-testid="v2-unattended-stop"]').exists()).toBe(true))
      const stop=wrapper.get('[data-testid="v2-unattended-stop"]')
      await vi.waitFor(()=>expect(stop.attributes('disabled')).toBeUndefined())
      expect(countPath('/unattended/tasks')).toBeGreaterThan(0)
      await stop.trigger('click')
      await vi.waitFor(()=>expect(stop.text()).toBe('继续确认排空'))
      await vi.waitFor(()=>expect(stop.attributes('disabled')).toBeUndefined())
      expect(countPath('/unattended/stop')).toBe(1)
      await stop.trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('V2 无人值守：已停止'))
      expect(stop.attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-testid="v2-reopen-current-site-hint"]').text()).toContain('局点 → 重新打开当前局点（已停止采集）')
      expect(countPath('/unattended/stop')).toBe(2)
      expect(countPath('/unattended/start')).toBe(0)
      release();await flushPromises()
      expect(wrapper.text()).toContain('V2 无人值守：已停止')
      assertNoLegacy()
    }finally{release();wrapper.unmount()}
  })

  it('keeps an explicit same-launch stop retry and forbids new plan start after response and status read are lost',async()=>{
    runtime.aggregateAvailable=true;runtime.loseStopResponse=true
    const wrapper=await openPage('heartbeat')
    try{
      await vi.waitFor(()=>expect(wrapper.find('[data-testid="v2-unattended-stop"]').exists()).toBe(true))
      const stop=wrapper.get('[data-testid="v2-unattended-stop"]')
      await vi.waitFor(()=>expect(stop.attributes('disabled')).toBeUndefined())
      await stop.trigger('click')
      await vi.waitFor(()=>expect(stop.text()).toBe('重试停止确认'))
      expect(stop.attributes('disabled')).toBeUndefined()
      expect(wrapper.find('[data-testid="ground-plan-start"]').exists()).toBe(false)
      expect(wrapper.text()).toContain('停止未确认')
      expect(wrapper.text()).not.toContain('V2 无人值守：已停止')
      runtime.failStatus=false
      await stop.trigger('click')
      await vi.waitFor(()=>expect(wrapper.text()).toContain('V2 无人值守：已停止'))
      expect(countPath('/unattended/stop')).toBe(2)
      expect(countPath('/unattended/start')).toBe(0)
      assertNoLegacy()
    }finally{wrapper.unmount()}
  })

  it('reads exact formal resource pressure, refreshes without creating a task and still allows drain or History',async()=>{
    runtime.resourceAction='HOLD_NEW_CAPTURE'
    const wrapper=await openPage('heartbeat')
    try{
      await vi.waitFor(()=>expect(wrapper.find('[data-testid="ground-native-resources"]').exists()).toBe(true))
      const resources=wrapper.get('[data-testid="ground-native-resources"]')
      await vi.waitFor(()=>expect(resources.text()).toContain('暂缓接纳新采集'))
      expect(resources.text()).toContain('持久化延迟偏高')
      expect(resources.text()).toContain('调度占用 1 / 2')
      expect(resources.text()).toContain('宿主 CPU 12.5%')
      runtime.resourceAction='STOP_CAPTURE'
      await resources.get('[data-testid="ground-native-resource-refresh"]').trigger('click')
      await vi.waitFor(()=>expect(resources.text()).toContain('停止接纳新采集'))
      expect(resources.text()).toContain('磁盘已触及预留空间')
      expect(wrapper.get('[data-testid="v2-unattended-stop"]').attributes('disabled')).toBeUndefined()
      expect(wrapper.get('[data-testid="v2-unattended-open-replay"]').attributes('disabled')).toBeUndefined()
      expect(countPath('/unattended/start')).toBe(0)
      assertNoLegacy()
    }finally{wrapper.unmount()}
  })

  it.each([
    {cycleState:'WAITING',syslog:'READY',label:'等候下一轮'},
    {cycleState:'WAITING',syslog:'RUNNING',label:'等候下一轮 · 仍有业务运行'},
    {cycleState:'FAILED',syslog:'READY',label:'续轮暂停 · 请核对结果'},
    {cycleState:'FAILED',syslog:'PARTIAL',label:'续轮暂停 · 仍有业务运行'},
  ])('distinguishes a terminal finite partial window, $cycleState and independent Syslog $syslog', async ({cycleState,syslog,label}) => {
    runtime.ownerStates={quick_ping:'PARTIAL',heartbeat:'PARTIAL',syslog}
    runtime.cycle={active:cycleState==='WAITING',state:cycleState,period_seconds:5,rounds_started:1,
      rounds_completed:cycleState==='WAITING'?1:0,last_results:[{owner:'quick_ping',status:'PARTIAL'},{owner:'heartbeat',status:'PARTIAL'}],
      fault:cycleState==='FAILED'?'QUICK_PING_ROUND_INCOMPLETE':null}
    const wrapper=await openPage('heartbeat')
    try {
      await vi.waitFor(()=>expect(wrapper.get('[data-testid="v2-unattended-control"]').text()).toContain('V2 无人值守：'+label))
      const owners=wrapper.get('[data-testid="v2-unattended-owner-status"]')
      expect(owners.get('[data-owner="quick_ping"]').text()).toContain('部分结束，请核对结果')
      expect(owners.get('[data-owner="heartbeat"]').text()).toContain('部分结束，请核对结果')
      if(syslog==='PARTIAL') expect(owners.get('[data-owner="syslog"]').text()).toContain('部分运行')
      expect(wrapper.get('[data-testid="v2-unattended-stop"]').attributes('disabled')).toBeUndefined()
      if(cycleState==='FAILED') expect(wrapper.get('[data-testid="v2-unattended-cycle"]').text()).toContain('停止新轮次：快速 Ping 批次未完整结束')
      assertNoLegacy()
    } finally {wrapper.unmount()}
  })

  it.each([
    {fault:'SYSLOG_CAPTURE_UNCONFIRMED', label:'所选 Syslog 监听未确认启动，已暂停自动续轮'},
    {fault:'SYSLOG_RUNTIME_UNCONFIRMED', label:'所选 Syslog 监听或原始数据写入不可用，已暂停自动续轮'},
  ])('reads a paused mixed cycle with completed Quick Ping and $fault', async ({fault,label}) => {
    runtime.cycle={active:false,state:'FAILED',period_seconds:5,rounds_started:1,rounds_completed:0,
      last_results:[{owner:'quick_ping',status:'COMPLETED'},{owner:'heartbeat',status:'PARTIAL'}],
      fault}
    const wrapper=await openPage('heartbeat')
    try {
      await vi.waitFor(()=>expect(wrapper.get('[data-testid="v2-unattended-cycle"]').text()).toContain(label))
      const cycle=wrapper.get('[data-testid="v2-unattended-cycle"]')
      expect(cycle.text()).toContain('轮次已完成')
      expect(countPath('/unattended/start')).toBe(0)
      expect(countPath('/unattended/stop')).toBe(0)
      assertNoLegacy()
    } finally {wrapper.unmount()}
  })

  it('opens the V2 History/Raw replay route from the formal unattended entry', async () => {
    const wrapper = await openPage('heartbeat', true)
    try {
      await waitPage(wrapper, '.native-heartbeat-page')
      await wrapper.get('[data-testid="v2-unattended-open-replay"]').trigger('click')
      await vi.waitFor(() => expect(wrapper.routeRouter.currentRoute.value.name).toBe('ground-unattended-replay'))
      expect(wrapper.routeRouter.currentRoute.value.query).toEqual({ from: 'unattended', tab: 'playback' })
      expect(wrapper.find('[data-testid="ground-replay-route"]').exists()).toBe(true)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  })

  it.each(['startup', 'local cancellation'] as const)('recovers pending Host %s after remount and a transient status error', async (pending) => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    runtime.aggregateAvailable = true
    const wrapper = await openPage('syslog', true)
    try {
      await waitPage(wrapper, '.native-syslog-page')
      await wrapper.routeRouter.push({ name: 'ground-unattended-replay' })
      await waitPage(wrapper, '[data-testid="ground-replay-route"]')
      if (pending === 'startup') runtime.aggregateRequestPending = true
      else runtime.cycle = {
        active: false, state: 'STOPPING', period_seconds: 7, rounds_started: 1, rounds_completed: 0,
        last_results: [], fault: null, generation: 7, local_stop_available: true, local_stop_pending: true,
      }
      runtime.statusError = 503
      await wrapper.routeRouter.push({ name: 'ground-unattended', query: { tab: 'syslog' } })
      await waitPage(wrapper, '.native-syslog-page')
      await vi.waitFor(() => expect(wrapper.text()).toContain('V2 无人值守状态暂不可读取'))
      expect(wrapper.find('[data-testid="ground-plan-start"]').exists()).toBe(false)
      expect(wrapper.get('[data-testid="mature-syslog-start"]').attributes('disabled')).toBeDefined()

      runtime.statusError = 0
      const reads = countPath('/unattended/status')
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
      expect(countPath('/unattended/status')).toBe(reads + 1)
      if (pending === 'startup') {
        expect(wrapper.text()).toContain('统一采集启动处理中')
        expect(wrapper.get('[data-testid="mature-syslog-start"]').attributes('disabled')).toBeDefined()
      } else {
        expect(wrapper.text()).toContain('本监测计划排空中')
        expect(wrapper.get('[data-testid="v2-unattended-cycle-stop"]').text()).toBe('继续确认本计划排空')
        expect(wrapper.find('[data-testid="ground-plan-start"]').exists()).toBe(false)
      }

      runtime.statusError = 503
      await vi.advanceTimersByTimeAsync(5000)
      await vi.waitFor(() => expect(wrapper.text()).toContain('V2 无人值守状态暂不可读取'))
      const readsBeforeLeaving = countPath('/unattended/status')
      await wrapper.routeRouter.push({ name: 'ground-unattended-replay' })
      await waitPage(wrapper, '[data-testid="ground-replay-route"]')
      await vi.advanceTimersByTimeAsync(10_000)
      expect(countPath('/unattended/status')).toBe(readsBeforeLeaving)
      expect(runtime.requests.every(request => request.method === 'GET')).toBe(true)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  }, 15000)

  it('shows a stopped Ground plan with unconfirmed Quick Ping results when reopening the route', async () => {
    runtime.aggregateAvailable = true
    const wrapper = await openPage('quick-ping', true)
    try {
      await waitPage(wrapper, '.native-quick-ping-page')
      await wrapper.routeRouter.push({ name: 'ground-unattended-replay' })
      await waitPage(wrapper, '[data-testid="ground-replay-route"]')
      runtime.cycle = {
        active: false, state: 'STOPPED', period_seconds: 20, rounds_started: 1, rounds_completed: 0,
        last_results: [{ owner: 'quick_ping', status: 'PARTIAL' }], fault: null,
        generation: 7, local_stop_available: false, local_stop_pending: false,
      }
      runtime.ownerStates.quick_ping = 'PARTIAL'
      await wrapper.routeRouter.push({ name: 'ground-unattended', query: { tab: 'quick-ping' } })
      await waitPage(wrapper, '.native-quick-ping-page')
      await vi.waitFor(() => expect(wrapper.text()).toContain('快速 Ping · 批次未完整结束，请核对结果'))
      expect(wrapper.find('[data-testid="v2-unattended-cycle-stop"]').exists()).toBe(false)
      expect(runtime.requests.every(request => request.method === 'GET')).toBe(true)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  }, 15000)

  it.each([401, 403, 409, 'wrong launch'] as const)('ends status recovery after definitive failure %s', async (failure) => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    runtime.statusError = 503
    const wrapper = await openPage('syslog', true)
    try {
      await waitPage(wrapper, '.native-syslog-page')
      await vi.waitFor(() => expect(wrapper.text()).toContain('V2 无人值守状态暂不可读取'))
      runtime.statusError = typeof failure === 'number' ? failure : 0
      runtime.wrongStatusLaunch = failure === 'wrong launch'
      const reads = countPath('/unattended/status')
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
      expect(countPath('/unattended/status')).toBe(reads + 1)
      runtime.statusError = 0
      runtime.wrongStatusLaunch = false
      await vi.advanceTimersByTimeAsync(10_000)
      expect(countPath('/unattended/status')).toBe(reads + 1)
      expect(wrapper.get('[data-testid="mature-syslog-start"]').attributes('disabled')).toBeDefined()
      expect(runtime.requests.every(request => request.method === 'GET')).toBe(true)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  }, 15000)

  it('serializes aggregate stop and polling, retries a confirmed pending drain, and blocks child starts for that launch', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    runtime.stopResults = ['DRAIN_PENDING', 'DRAINED']
    runtime.groundSyslog = { run_id: 10, session_id: 11, state: 'STOP_AVAILABLE' }
    let release!: () => void
    runtime.stopGate = new Promise<void>(resolve => { release = resolve })
    const wrapper = await openPage('quick-ping')
    try {
      await waitPage(wrapper, '.native-quick-ping-page')
      await vi.waitFor(() => expect(wrapper.findAll('button').find(button => button.text() === '开始检测')?.element.disabled).toBe(false))
      const stop = wrapper.get('[data-testid="v2-unattended-stop"]')
      await stop.trigger('click')
      await vi.waitFor(() => expect(countPath('/unattended/stop')).toBe(1))
      const originalStop=runtime.requests.find(request=>request.path.endsWith('/unattended/stop'))!
      emitRuntime({state:'ready'})
      await flushPromises()
      expect(originalStop.signal?.aborted).toBe(false)
      expect(stop.attributes('disabled')).toBeDefined()
      const statusCount = countPath('/unattended/status')
      await vi.advanceTimersByTimeAsync(5000)
      expect(countPath('/unattended/status')).toBe(statusCount)
      expect(stop.attributes('disabled')).toBeDefined()
      expect(wrapper.findAll('button').find(button => button.text() === '开始检测')?.element.disabled).toBe(true)
      await stop.trigger('click')
      expect(countPath('/unattended/stop')).toBe(1)
      release()
      await vi.waitFor(() => expect(stop.text()).toBe('继续确认排空'))
      await vi.waitFor(() => expect(stop.attributes('disabled')).toBeUndefined())
      expect(wrapper.text()).toContain('仍有所有者排空未确认')
      expect(wrapper.text()).not.toContain('V2 无人值守：已停止')
      expect(wrapper.find('[data-testid="v2-ground-syslog-run"]').exists()).toBe(false)
      await stop.trigger('click')
      await vi.waitFor(() => expect(wrapper.text()).toContain('V2 无人值守：已停止'))
      expect(wrapper.get('[data-testid="v2-ground-syslog-run"]').text()).toContain('已停止并确认归档')
      expect(wrapper.find('[data-testid="v2-ground-syslog-stop"]').exists()).toBe(false)
      expect(countPath('/unattended/stop')).toBe(2)
      expect(stop.attributes('disabled')).toBeDefined()
      expect(wrapper.findAll('button').find(button => button.text() === '开始检测')?.element.disabled).toBe(true)
      expect(countPath('/quick-ping/start')).toBe(0)
      assertNoLegacy()
    } finally { release(); wrapper.unmount() }
  }, 15000)

  it('invalidates an in-flight stop on site/runtime loss and ignores a late native reply', async () => {
    let release!: () => void
    runtime.stopGate = new Promise<void>(resolve => { release = resolve })
    const wrapper = await openPage('quick-ping')
    try {
      await waitPage(wrapper, '.native-quick-ping-page')
      await vi.waitFor(() => expect(wrapper.get('[data-testid="v2-unattended-stop"]').attributes('disabled')).toBeUndefined())
      await wrapper.get('[data-testid="v2-unattended-stop"]').trigger('click')
      await vi.waitFor(() => expect(countPath('/unattended/stop')).toBe(1))
      const stop = runtime.requests.find(request => request.path.endsWith('/unattended/stop'))!
      markSiteContextSwitching()
      emitRuntime({ state: 'starting' })
      await nextTick(); await flushPromises()
      expect(stop.signal?.aborted).toBe(true)
      delete runtime.config.integerPersistentReadOnly
      release()
      await flushPromises()
      expect(wrapper.text()).toContain('V2 无人值守：未读取')
      expect(wrapper.text()).not.toContain('V2 无人值守：已停止')
      expect(wrapper.get('[data-testid="v2-unattended-stop"]').attributes('disabled')).toBeDefined()
      const count = runtime.requests.length
      emitRuntime({ state: 'failed' })
      await nextTick(); await flushPromises()
      expect(runtime.requests.length).toBe(count)
      assertNoLegacy()
    } finally { release(); wrapper.unmount() }
  })

  it('reports finalization failure and keeps a verified aggregate state when the Tasks evidence lookup fails', async () => {
    runtime.stopResults = ['DRAIN_FAILED']
    const wrapper = await openPage('syslog')
    try {
      await waitPage(wrapper, '.native-syslog-page')
      const stop = wrapper.get('[data-testid="v2-unattended-stop"]')
      await vi.waitFor(() => expect(stop.attributes('disabled')).toBeUndefined())
      runtime.failTasks = true
      await stop.trigger('click')
      await vi.waitFor(() => expect(wrapper.text()).toContain('V2 无人值守：停止失败'))
      expect(wrapper.get('[data-owner="syslog"]').text()).toContain('持久化收尾失败')
      expect(wrapper.get('[data-owner="heartbeat"]').text()).toContain('已经排空')

      expect(wrapper.text()).toContain('统一任务证据暂不可读取')
      expect(wrapper.text()).toContain('不可重新启动此运行')
      expect(wrapper.text()).not.toContain('V2 无人值守：已停止')
      expect(stop.attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-testid="mature-syslog-start"]').attributes('disabled')).toBeDefined()
      assertNoLegacy()
    } finally { wrapper.unmount() }
  })

  it('explicitly retries only the failed exact archive and keeps terminal admission closed', async () => {
    runtime.groundSyslogTerminalRecovery = true
    runtime.drainState = 'DRAIN_FAILED'
    const wrapper = await openPage('syslog')
    const retry = '[data-testid="v2-ground-syslog-terminal-retry"]'
    try {
      await vi.waitFor(() => expect(wrapper.find(retry).exists()).toBe(true))
      expect(wrapper.get('[data-testid="v2-unattended-stop"]').attributes('disabled')).toBeDefined()
      await wrapper.get(retry).trigger('click')
      await vi.waitFor(() => expect(wrapper.text()).toContain('上次 Syslog 归档失败，本次复核已确认。'))
      expect(wrapper.find(retry).exists()).toBe(false)
      expect(wrapper.get('[data-testid="v2-ground-syslog-run"]').text()).toContain('已停止并确认归档')
      expect(wrapper.get('[data-testid="mature-syslog-start"]').attributes('disabled')).toBeDefined()
      expect(runtime.groundSyslogStops).toBe(1)
      expect(countPath('/unattended/stop')).toBe(0)
      runtime.drainState = 'DRAIN_FAILED'
      await wrapper.findAll('button').find(button => button.text() === '刷新统一状态')!.trigger('click')
      await vi.waitFor(() => expect(wrapper.text()).toContain('Host 无人值守终止状态不一致'))
      expect(wrapper.find(retry).exists()).toBe(false)
      expect(wrapper.text()).toContain('已停止并确认归档')
      assertNoLegacy()
    } finally { wrapper.unmount() }
  })

  it('mounts the actual native Heartbeat route, polls only while visible, and reads durable facts after stop', async () => {
    const wrapper = await openPage('heartbeat')
    try {
      await waitPage(wrapper, '.native-heartbeat-page')
      expect(countPath('/heartbeat/status')).toBeGreaterThan(0)
      const initial = countPath('/heartbeat/status')
      await vi.waitFor(() => expect(countPath('/heartbeat/status')).toBeGreaterThan(initial), { timeout: 1800 })
      const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
      document.dispatchEvent(new Event('visibilitychange'))
      await flushPromises()
      const hiddenCount = countPath('/heartbeat/status')
      await new Promise(resolve => setTimeout(resolve, 1100))
      expect(countPath('/heartbeat/status')).toBe(hiddenCount)
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
      await vi.waitFor(() => expect(countPath('/heartbeat/status')).toBeGreaterThan(hiddenCount))
      hidden.mockRestore()
      await flushPromises()
      const stop = wrapper.findAll('button').find(button => button.text() === '停止检测')!
      expect(stop.element.disabled).toBe(false)
      await stop.trigger('click')
      await vi.waitFor(() => expect(wrapper.find('[data-testid="mature-heartbeat-facts"]').exists()).toBe(true))
      expect(countPath('/heartbeat/stop')).toBe(1)
      expect(wrapper.text()).toContain('停止状态：已确认完成')
      expect(wrapper.text()).toContain('4')
      expect(wrapper.find('[data-testid="legacy-ground"]').exists()).toBe(false)
      assertNoLegacy()
    } finally { wrapper.unmount() }
    const after = runtime.requests.length
    await new Promise(resolve => setTimeout(resolve, 1100))
    expect(runtime.requests.length).toBe(after)
    expect(runtime.listeners.size).toBe(0)
  })

  it.each([true, false, null])('uses verified release %s after a Syslog stop HTTP 503', async (released) => {
    const wrapper = await openPage('syslog', true)
    runtime.syslogStopRelease = released
    try {
      await waitPage(wrapper, '.native-syslog-page')
      const start = wrapper.get<HTMLButtonElement>('[data-testid="mature-syslog-start"]')
      const stop = wrapper.get<HTMLButtonElement>('[data-testid="mature-syslog-stop"]')
      await vi.waitFor(() => expect(start.element.disabled).toBe(false))
      await start.trigger('click')
      await vi.waitFor(() => expect(wrapper.text()).toContain('TCP / UDP 均监听'))
      const statusCalls = countPath('/syslog/status')
      await stop.trigger('click')
      await vi.waitFor(() => expect(countPath('/syslog/status')).toBeGreaterThan(statusCalls))
      await vi.waitFor(() => expect(start.element.disabled).toBe(!released))
      expect(stop.element.disabled).toBe(released === true)
      if (released) {
        expect(wrapper.text()).toContain('监听已停止，持久化收尾未确认')
        await start.trigger('click')
        await vi.waitFor(() => expect(wrapper.text()).toContain('TCP / UDP 均监听'))
        expect(wrapper.text()).toContain('上次停止的持久化收尾未确认')
        expect(countPath('/syslog/reopen')).toBe(2)
      } else {
        expect(wrapper.text()).toContain('停止尚未确认完成')
        expect(countPath('/syslog/reopen')).toBe(1)
      }
    } finally { wrapper.unmount() }
  })

  it.each(['admitted', 'admission denied', 'status forbidden'] as const)('reconciles delayed formal Syslog stop readback when %s', async (result) => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    runtime.syslogRuntimeOwner = true
    runtime.syslogStopRelease = true
    runtime.syslogAdmitAfterRelease = result === 'admitted'
    const wrapper = await openPage('syslog', true)
    try {
      await waitPage(wrapper, '.native-syslog-page')
      const start = wrapper.get<HTMLButtonElement>('[data-testid="mature-syslog-start"]')
      const stop = wrapper.get<HTMLButtonElement>('[data-testid="mature-syslog-stop"]')
      await vi.waitFor(() => expect(start.element.disabled).toBe(false))
      await start.trigger('click')
      await vi.waitFor(() => expect(stop.element.disabled).toBe(false))

      runtime.syslogStatusError = 503
      await stop.trigger('click')
      await vi.waitFor(() => expect(stop.element.disabled).toBe(false))
      expect(wrapper.text()).toContain('停止尚未确认完成')
      expect(start.element.disabled).toBe(true)

      runtime.syslogStatusError = result === 'status forbidden' ? 403 : 0
      const reads = countPath('/syslog/status')
      await vi.advanceTimersByTimeAsync(2000)
      await flushPromises()
      expect(countPath('/syslog/status')).toBe(reads + 1)
      if (result === 'status forbidden') {
        runtime.syslogStatusError = 0
        await vi.advanceTimersByTimeAsync(4000)
        expect(countPath('/syslog/status')).toBe(reads + 1)
        expect(wrapper.text()).toContain('停止尚未确认完成')
        expect(wrapper.text()).toContain('当前工作区暂未授权 Syslog')
        expect(start.element.disabled).toBe(true)
      } else {
        expect(wrapper.text()).toContain('监听已停止，持久化收尾未确认')
        expect(wrapper.text()).not.toContain('停止尚未确认完成')
        expect(stop.element.disabled).toBe(true)
        expect(start.element.disabled).toBe(result === 'admission denied')
      }
      expect(countPath('/syslog/reopen')).toBe(1)
      expect(countPath('/syslog/stop')).toBe(1)
      assertNoLegacy()
    } finally { wrapper.unmount() }
  }, 15000)

  it('mounts the actual Syslog and Quick Ping pages, switches safely, and never falls back after scope loss', async () => {
    const wrapper = await openPage('quick-ping', true)
    async function selectTab(tab: string) {
      // Real original ElementPlus tab interaction; the route drives the page
      // props, without a manual URL or renderer-supplied business IDs.
      await wrapper.get('#tab-' + tab).trigger('click')
      await vi.waitFor(() => expect(wrapper.routeRouter.currentRoute.value.query.tab).toBe(tab))
      expect(wrapper.routeRouter.currentRoute.value.query.fixture).toBe('preserve')
      expect(wrapper.routeRouter.currentRoute.value.hash).toBe('#history')
    }
    try {
      await vi.waitFor(() => expect(wrapper.text()).toContain('V2 无人值守：运行中'))
      await waitPage(wrapper, '.native-quick-ping-page')
      await selectTab('heartbeat')
      await waitPage(wrapper, '.native-heartbeat-page')
      expect(countPath('/heartbeat/status')).toBeGreaterThan(0)
      await selectTab('syslog')
      await waitPage(wrapper, '.native-syslog-page')
      await vi.waitFor(() => expect(wrapper.text()).toContain('5514'))
      expect(wrapper.find('[data-testid="mature-syslog-protocols"]').exists()).toBe(true)
      expect(countPath('/syslog/config')).toBeGreaterThan(0)
      await wrapper.find('[data-testid="mature-syslog-start"]').trigger('click')
      await vi.waitFor(() => expect(wrapper.text()).toContain('TCP / UDP 均监听'))
      await wrapper.find('[data-testid="mature-syslog-stop"]').trigger('click')
      await flushPromises()
      expect(countPath('/syslog/stop')).toBe(1)

      await selectTab('quick-ping')
      await waitPage(wrapper, '.native-quick-ping-page')
      await vi.waitFor(() => expect(wrapper.text()).toContain('已登记检测设备 · 192.0.2.10'))
      const start = wrapper.findAll('button').find(button => button.text() === '开始检测')!
      expect(start.element.disabled).toBe(false)
      await start.trigger('click')
      await vi.waitFor(() => expect(wrapper.text()).toContain('已完成'))
      expect(countPath('/quick-ping/start')).toBe(1)
      expect(countPath('/quick-ping/history')).toBe(1)
      expect(wrapper.find('.native-syslog-page').exists()).toBe(false)
      assertNoLegacy()

      markSiteContextSwitching()
      emitRuntime({ state: 'starting' })
      await nextTick(); await flushPromises()
      delete runtime.config.integerPersistentReadOnly
      runtime.product = false
      emitRuntime({ state: 'failed' })
      await nextTick()
      const before = runtime.requests.length
      await selectTab('heartbeat')
      await waitPage(wrapper, '.native-heartbeat-page')
      expect(wrapper.findAll('button').find(button => button.text() === '开始检测')?.element.disabled).toBe(true)
      await selectTab('syslog')
      await waitPage(wrapper, '.native-syslog-page')
      expect(wrapper.find('[data-testid="mature-syslog-start"]').attributes('disabled')).toBeDefined()
      await selectTab('quick-ping')
      await waitPage(wrapper, '.native-quick-ping-page')
      expect(wrapper.find('[data-testid="legacy-ground"]').exists()).toBe(false)
      expect(runtime.requests.length).toBe(before)
      assertNoLegacy()
    } finally { wrapper.unmount() }
    // Trusted site mode is sticky across route remount when scope disappears.
    const reopened = await openPage('heartbeat')
    try {
      await waitPage(reopened, '.native-heartbeat-page')
      expect(reopened.text()).toMatch(/当前局点暂时无法进行 Heartbeat|正在切换局点/)
      assertNoLegacy()
    } finally { reopened.unmount() }
  })

  it('keeps the existing non-V2 parent and execution route, while unsupported V2 tabs remain unavailable', async () => {
    runtime.product = false
    setSiteContextMode('legacy')
    delete runtime.config.integerPersistentReadOnly
    const legacy = await openPage('')
    try { await waitPage(legacy, '[data-testid="legacy-ground"]') } finally { legacy.unmount() }
    const execution = await openPage('execution')
    try { await waitPage(execution, '[data-testid="execution"]') } finally { execution.unmount() }
    setSiteContextMode('v2-product')
    const unavailable = await openPage('history')
    try {
      await vi.waitFor(() => expect(unavailable.text()).toContain('功能暂不可用'), { timeout: 6000 })
      expect(unavailable.find('[data-testid="legacy-ground"]').exists()).toBe(false)
      assertNoLegacy()
    } finally { unavailable.unmount() }
  })
})

it('reports a colliding Heartbeat address as dependency waiting, not dispatched or timed out',async()=>{
  runtime.heartbeatBatch={active:true,state:'RUNNING',round:1,complete_windows:false,items:[
    {device_id:4,address_id:2,address:'192.0.2.4',role:'PRIMARY',state:'NOT_STARTED',reason:'WAITING_FOR_QUICK_PING_DEVICE',run_id:null,
     task_count:null,observed:null,raw_only:null,unobserved:null,failed:null,pending:null},
    {device_id:7,address_id:3,address:'192.0.2.7',role:'PRIMARY',state:'NOT_STARTED',reason:'WAITING_FOR_SHARED_SLOT',run_id:null,
     task_count:null,observed:null,raw_only:null,unobserved:null,failed:null,pending:null}
  ]}
  const wrapper=await openPage('quick-ping')
  try{
    await waitPage(wrapper,'.native-quick-ping-page')
    await vi.waitFor(()=>expect(wrapper.get('[data-testid="v2-heartbeat-batch"]').text()).toContain('等待同设备快速 Ping 完成（尚未接纳）'))
    expect(wrapper.get('[data-testid="v2-heartbeat-batch"]').text()).toContain('等待共享采集资源（尚未接纳）')
    expect(wrapper.get('[data-testid="v2-heartbeat-batch"]').text()).not.toContain('排队超时')
  }finally{wrapper.unmount()}
},15000)


it('shows other in-flight aggregate requests and blocks duplicate mature start while stop remains available',async()=>{
  runtime.aggregateAvailable=true
  runtime.aggregateRequestPending=true
  const wrapper=await openPage('syslog')
  try{
    await waitPage(wrapper,'.native-syslog-page')
    await vi.waitFor(()=>expect(wrapper.text()).toContain('统一采集启动处理中'))
    expect(wrapper.text()).not.toContain('尚不支持全部业务一次启动')
    expect(wrapper.get('[data-testid="mature-syslog-start"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="v2-unattended-stop"]').attributes('disabled')).toBeUndefined()
    assertNoLegacy()
  }finally{wrapper.unmount()}
},15000)

it.each([true, false])('renders the stopped Heartbeat plan with confirmed slot failure %s', async (failed) => {
  const wrapper = await openPage('heartbeat', true)
  try {
    await waitPage(wrapper, '.native-heartbeat-page')
    await wrapper.routeRouter.push({ name: 'ground-unattended-replay' })
    await waitPage(wrapper, '[data-testid="ground-replay-route"]')
    const state = failed ? 'PARTIAL' : 'CANCELLED'
    runtime.cycle = { active: false, state: 'STOPPED', period_seconds: 20, rounds_started: 1, rounds_completed: 0,
      last_results: [{ owner: 'heartbeat', status: state }], fault: null, generation: 7,
      local_stop_available: false, local_stop_pending: false }
    runtime.heartbeatBatch = { active: false, round: 1, state, complete_windows: false, items: [
      { device_id: 4, address_id: 5, address: '192.0.2.10', role: 'PRIMARY', run_id: 7,
        state: failed ? 'UNCONFIRMED' : 'CANCELLED', reason: null, task_count: 16, observed: 0,
        raw_only: 0, unobserved: failed ? 15 : 16, failed: failed ? 1 : 0, pending: 0 },
    ] }
    runtime.ownerStates.heartbeat = state
    await wrapper.routeRouter.push({ name: 'ground-unattended', query: { tab: 'heartbeat' } })
    await waitPage(wrapper, '[data-testid="v2-heartbeat-batch"]')
    expect(wrapper.get('[data-testid="v2-heartbeat-batch"]').text()).toContain(failed ? '未确认' : '已取消')
    expect(wrapper.get('[data-owner="heartbeat"]').text()).toContain(failed ? '部分结束，请核对结果' : '已取消')
    expect(wrapper.text()).toContain(failed ? 'Heartbeat · 批次未完整结束，请核对结果' : 'Heartbeat · 已取消')
    expect(wrapper.find('[data-testid="v2-unattended-cycle-stop"]').exists()).toBe(false)
    expect(runtime.requests.every(request => request.method === 'GET')).toBe(true)
    assertNoLegacy()
  } finally { wrapper.unmount() }
}, 15000)
