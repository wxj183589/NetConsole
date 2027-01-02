import { describe, expect, it, vi } from 'vitest'

import { runSwitchBatchInWaves } from '../src/main/switch-batch'

const targets = [
  { device_id: '11', address_id: '21', role: 'PRIMARY' as const, address: '192.0.2.11' },
  { device_id: '12', address_id: '22', role: 'PRIMARY' as const, address: '192.0.2.12' },
  { device_id: '13', address_id: '23', role: 'PRIMARY' as const, address: '192.0.2.13' },
]

describe('switch batch Electron admission waves', () => {
  it('enters two targets concurrently and preserves each owner result', async () => {
    let active = 0
    let maximumActive = 0
    const entered: string[] = []
    let release!: () => void
    const gate = new Promise<void>(resolve => { release = resolve })
    const runTarget = vi.fn(async target => {
      entered.push(target.device_id)
      active += 1
      maximumActive = Math.max(maximumActive, active)
      if (entered.length === 2) release()
      await gate
      active -= 1
      return {
        status: target.device_id === '11' ? 'observed' as const : 'raw_only' as const,
        task_id: target.device_id === '11' ? '101' : '102',
        session_id: target.device_id === '11' ? '201' : '202',
        count: target.device_id === '11' ? 4 : null,
        raw_receipt_sha256: target.device_id === '11' ? 'a'.repeat(64) : 'b'.repeat(64),
      }
    })

    const result = await runSwitchBatchInWaves(targets.slice(0, 2), runTarget)

    expect(maximumActive).toBe(2)
    expect(entered).toEqual(['11', '12'])
    expect(runTarget).toHaveBeenCalledTimes(2)
    expect(result).toMatchObject({ status: 'completed', items: [
      { device_id: '11', status: 'observed', task_id: '101', session_id: '201', fact_count: 4, raw_receipt_sha256: 'a'.repeat(64) },
      { device_id: '12', status: 'raw_only', task_id: '102', session_id: '202', fact_count: null, raw_receipt_sha256: 'b'.repeat(64) },
    ] })
  })

  it('continues later waves after one failed target and summarizes partial success', async () => {
    const runTarget = vi.fn(async target => ({
      status: target.device_id === '11' ? 'failed' as const : 'observed' as const,
    }))

    const result = await runSwitchBatchInWaves(targets, runTarget)

    expect(runTarget).toHaveBeenCalledTimes(3)
    expect(runTarget.mock.calls.map(([target]) => target.device_id)).toEqual(['11', '12', '13'])
    expect(result.status).toBe('partial')
    expect(result.items.map(item => item.status)).toEqual(['failed', 'observed', 'observed'])
  })

  it('continues later waves after one unconfirmed target and preserves unconfirmed status', async () => {
    const runTarget = vi.fn(async target => ({ status: target.device_id === '11' ? 'unconfirmed' as const : 'observed' as const }))

    const result = await runSwitchBatchInWaves(targets, runTarget)

    expect(runTarget).toHaveBeenCalledTimes(3)
    expect(runTarget.mock.calls.map(([target]) => target.device_id)).toEqual(['11', '12', '13'])
    expect(result.status).toBe('unconfirmed')
    expect(result.items.map(item => item.status)).toEqual(['unconfirmed', 'observed', 'observed'])
  })
})

import { runConfirmedSwitchTarget } from '../src/main/switch-batch'
import { createPersistentNativeCollectionScope } from '../scripts/persistent-shell-scope.mjs'
import type { LocalSshCredentialScope, SwitchCredentialScope, V2SwitchStopProof } from '../scripts/persistent-catalog-launch.mjs'

const siteId='9',launchId='a'.repeat(32)
const selected={...targets[0]!,role:'BACKUP' as const}
function fixtures(){
  const saved:LocalSshCredentialScope={...selected,site_id:siteId,configured:true,unreadable:false,scope_key:'scope'}
  const scope:SwitchCredentialScope={...selected,site_id:siteId,launch_id:launchId,source_id:'1',generation_id:'2',local_device_id:'3'}
  const prepared={scope,provide:vi.fn(async()=> 'accepted' as const),
    provideSaved:vi.fn(async()=> 'accepted' as const),cancel:vi.fn(async()=> 'cancelled' as const),
    stop:vi.fn<()=>Promise<V2SwitchStopProof|undefined>>(),
    collect:vi.fn<()=>Promise<import('../src/shared/bridge').V2NativeCollectionResult>>(async()=>({status:'observed',task_id:'101',session_id:'201',fact_count:1,raw_receipt_sha256:'a'.repeat(64)}))}
  const owned={siteId,launchId,localSshStatus:vi.fn(async()=>saved),prepareRuntimeCollection:vi.fn(async()=>prepared)}
  return {owned,prepared,saved}
}

it('does not prepare or execute a stale confirmed switch address or missing saved credential', async()=>{
  for (const changed of [{role:'PRIMARY' as const}, {address:'192.0.2.99'}, {configured:false}, {unreadable:true}]) {
    const {owned,prepared,saved}=fixtures()
    owned.localSshStatus.mockResolvedValue({...saved,...changed})
    const result=await runConfirmedSwitchTarget('switch-lldp',selected,owned,()=>true)
    expect(result).toMatchObject({status:'failed',reason:('role' in changed || 'address' in changed)?'target_changed':'saved_credential_unavailable'})
    expect(owned.prepareRuntimeCollection).not.toHaveBeenCalled()
    expect(prepared.collect).not.toHaveBeenCalled()
  }
})

it('cancels a prepared target that changed before supplying credentials; exact target uses only saved credentials',async()=>{
  const first=fixtures()
  first.prepared.scope={...first.prepared.scope,address:'192.0.2.99'}
  expect(await runConfirmedSwitchTarget('switch-lldp',selected,first.owned,()=>true)).toEqual({status:'failed',reason:'target_changed'})
  expect(first.prepared.cancel).toHaveBeenCalledOnce()
  expect(first.prepared.provideSaved).not.toHaveBeenCalled()
  expect(first.prepared.collect).not.toHaveBeenCalled()
  const second=fixtures()
  const started=vi.fn()
  expect(await runConfirmedSwitchTarget('switch-lldp',selected,second.owned,()=>true,started)).toMatchObject({status:'observed'})
  expect(second.prepared.provide).not.toHaveBeenCalled()
  expect(second.prepared.provideSaved).toHaveBeenCalledExactlyOnceWith(second.saved)
  expect(second.prepared.collect).toHaveBeenCalledOnce()
  expect(started).toHaveBeenCalledOnce()
})

it('keeps original single private preparation fence while two actual captures overlap',async()=>{
  const scope=createPersistentNativeCollectionScope()
  let inFlight=0,max=0
  let release!:()=>void
  const gate=new Promise<void>(resolve=>{release=resolve})
  const results=await runSwitchBatchInWaves(targets.slice(0,2),async(target,admitted)=>{
    const ticket=scope.reserve(target.device_id,{operation:'switch-lldp',addressId:target.address_id})
    await Promise.resolve()
    const pending=(async()=>{
      inFlight++;max=Math.max(max,inFlight)
      ticket.captureStarted()
      admitted?.()
      if(inFlight===2)release()
      await gate
      inFlight--
      return {status:'observed' as const}
    })()
    ticket.attach(pending)
    try{return await pending}
    finally{ticket.finish('observed')}
  },true)
  expect(max).toBe(2)
  expect(results.status).toBe('completed')
  expect(scope.busyForFile()).toBe(false)
})

it('stops before the second serialized target is prepared and marks later waves not submitted',async()=>{
  const controller=new AbortController()
  const run=vi.fn(async(_target,admitted?:()=>void)=>{
    controller.abort()
    admitted?.()
    return {status:'cancelled' as const,task_id:'101',session_id:'201',drainConfirmed:true}
  })
  const result=await runSwitchBatchInWaves(targets,run,true,controller.signal)
  expect(run).toHaveBeenCalledOnce()
  expect(result).toMatchObject({status:'cancelled',items:[{status:'cancelled',task_id:'101'},{status:'not_submitted'},{status:'not_submitted'}]})
  expect(result.items[0]).not.toHaveProperty('drainConfirmed')
  expect(result.items[2]).not.toHaveProperty('task_id')
})

it('requests the exact active stop, preserves native Raw-only evidence and leaves no stale shell fence',async()=>{
  const controller=new AbortController(),{owned,prepared}=fixtures()
  const first:V2SwitchStopProof={task_id:'101',session_id:'201',state:'RUNNING',outcome:null,fact_count:null,raw_receipt_sha256:null,drain:'DRAIN_PENDING'}
  const final:V2SwitchStopProof={...first,state:'RAW_ONLY',outcome:'RAW_ONLY',raw_receipt_sha256:'b'.repeat(64),drain:'DRAINED'}
  let finish!:(value:any)=>void
  prepared.collect.mockReturnValue(new Promise(resolve=>{finish=resolve}))
  prepared.stop.mockResolvedValueOnce(first).mockResolvedValueOnce(final)
  const shell=createPersistentNativeCollectionScope()
  const ticket=shell.reserve(selected.device_id,{operation:'switch-lldp',addressId:selected.address_id})
  const collected=runConfirmedSwitchTarget('switch-lldp',selected,owned,()=>true,recover=>{ticket.captureStarted(recover);controller.abort()},controller.signal)
  ticket.attach(collected)
  await vi.waitFor(()=>expect(prepared.stop).toHaveBeenCalledOnce())
  finish({status:'failed'})
  const result=await collected
  ticket.finish(result.status,result.drainConfirmed)
  expect(result).toMatchObject({status:'raw_only',task_id:'101',session_id:'201',raw_receipt_sha256:'b'.repeat(64),drainConfirmed:true})
  expect(prepared.stop).toHaveBeenCalledTimes(2)
  expect(prepared.cancel).not.toHaveBeenCalled()
  expect(shell.busyForFile()).toBe(false)
})

it('a stopped preflight never collects and a confirmed native cancellation clears the exact shell ticket',async()=>{
  const controller=new AbortController(),{owned,prepared}=fixtures()
  prepared.provideSaved.mockImplementation(async()=>{controller.abort();return 'accepted'})
  prepared.stop.mockResolvedValue({task_id:'101',session_id:'201',state:'CANCELLED',outcome:'CANCELLED',fact_count:null,raw_receipt_sha256:null,drain:'DRAINED'})
  const shell=createPersistentNativeCollectionScope()
  const ticket=shell.reserve(selected.device_id,{operation:'switch-lldp',addressId:selected.address_id})
  const pending=runConfirmedSwitchTarget('switch-lldp',selected,owned,()=>true,recover=>ticket.captureStarted(recover),controller.signal)
  ticket.attach(pending)
  const result=await pending
  ticket.finish(result.status,result.drainConfirmed)
  expect(result).toEqual({status:'cancelled',task_id:'101',session_id:'201',reason:'cancelled',drainConfirmed:true})
  expect(prepared.collect).not.toHaveBeenCalled()
  expect(shell.busyForFile()).toBe(false)
})

it('keeps a drained LLDP CANCELLED task and its verified Raw, instead of recasting it as RAW_ONLY',async()=>{
  const controller=new AbortController(),{owned,prepared}=fixtures()
  prepared.collect.mockResolvedValue({status:'raw_only' as const,task_id:'101',session_id:'201',fact_count:null,raw_receipt_sha256:'c'.repeat(64)})
  prepared.stop.mockResolvedValue({task_id:'101',session_id:'201',state:'CANCELLED',outcome:'CANCELLED',fact_count:null,
    raw_receipt_sha256:'c'.repeat(64),drain:'DRAINED'})
  const result=await runConfirmedSwitchTarget('switch-lldp',selected,owned,()=>true,()=>controller.abort(),controller.signal)
  expect(result).toEqual({status:'cancelled',task_id:'101',session_id:'201',reason:'cancelled',raw_receipt_sha256:'c'.repeat(64),drainConfirmed:true})
})
