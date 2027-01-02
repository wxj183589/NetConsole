import { describe, expect, it, vi } from 'vitest'

import { runMeshBatchAfterConfirmation, runMeshBatchInWaves } from '../src/main/mesh-batch'
import { runConfirmedSwitchTarget } from '../src/main/switch-batch'
import { createPersistentNativeCollectionScope } from '../scripts/persistent-shell-scope.mjs'

const targets = [
  { device_id: '11', address_id: '21', role: 'PRIMARY' as const, address: '192.0.2.11' },
  { device_id: '12', address_id: '22', role: 'BACKUP' as const, address: '192.0.2.12' },
  { device_id: '13', address_id: '23', role: 'PRIMARY' as const, address: '192.0.2.13' },
]

describe('MESH batch Electron admission waves', () => {
  it('cancels during operator confirmation without starting a target', async () => {
    let resolveConfirmation!: (confirmed: boolean) => void
    const confirmation = new Promise<boolean>(resolve => { resolveConfirmation = resolve })
    let cancel: (() => void) | undefined
    const runTarget = vi.fn(async () => ({ status: 'observed' as const }))
    const pending = runMeshBatchAfterConfirmation(
      targets, () => confirmation, () => true, handler => { cancel = handler }, runTarget,
    )

    cancel?.()
    resolveConfirmation(true)

    await expect(pending).resolves.toEqual({ status: 'cancelled', items: [] })
    expect(runTarget).not.toHaveBeenCalled()
    expect(cancel).toBeUndefined()
  })

  it('enters two targets together and retains each target result', async () => {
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
      return target.device_id === '11'
        ? { status: 'observed' as const, task_id: '51', session_id: '61', count: 3, raw_receipt_sha256: 'a'.repeat(64) }
        : { status: 'raw_only' as const, task_id: '52', session_id: '62', count: null, raw_receipt_sha256: 'b'.repeat(64) }
    })

    const result = await runMeshBatchInWaves(targets.slice(0, 2), runTarget)

    expect(maximumActive).toBe(2)
    expect(entered).toEqual(['11', '12'])
    expect(runTarget).toHaveBeenCalledTimes(2)
    expect(result).toMatchObject({ status: 'partial', items: [
      { device_id: '11', status: 'observed' },
      { device_id: '12', status: 'raw_only' },
    ] })
    expect(result.items).toMatchObject([
      { task_id: '51', session_id: '61', fact_count: 3, raw_receipt_sha256: 'a'.repeat(64) },
      { task_id: '52', session_id: '62', fact_count: null, raw_receipt_sha256: 'b'.repeat(64) },
    ])
  })

  it('continues later waves after one failed target and summarizes partial success', async () => {
    const runTarget = vi.fn(async target => ({
      status: target.device_id === '11' ? 'failed' as const : 'observed' as const,
    }))

    const result = await runMeshBatchInWaves(targets, runTarget)

    expect(runTarget).toHaveBeenCalledTimes(3)
    expect(runTarget.mock.calls.map(([target]) => target.device_id)).toEqual(['11', '12', '13'])
    expect(result.status).toBe('partial')
    expect(result.items.map(item => item.status)).toEqual(['failed', 'observed', 'observed'])
  })

  it('continues later waves after one unconfirmed target and preserves unconfirmed status', async () => {
    const runTarget = vi.fn(async target => ({ status: target.device_id === '11' ? 'unconfirmed' as const : 'observed' as const }))

    const result = await runMeshBatchInWaves(targets, runTarget)

    expect(runTarget).toHaveBeenCalledTimes(3)
    expect(runTarget.mock.calls.map(([target]) => target.device_id)).toEqual(['11', '12', '13'])
    expect(result.status).toBe('unconfirmed')
    expect(result.items.map(item => item.status)).toEqual(['unconfirmed', 'observed', 'observed'])
  })

  it('stops before the next wave while retaining completed target evidence', async () => {
    let cancel = false
    const runTarget = vi.fn(async target => ({ status: 'observed' as const, task_id: target.device_id }))

    const result = await runMeshBatchInWaves(targets, runTarget, () => cancel)

    expect(result.status).toBe('completed')
    cancel = true
    const cancelled = await runMeshBatchInWaves(targets, runTarget, () => cancel)
    expect(cancelled).toEqual({ status: 'cancelled', items: [] })

    cancel = false
    const partial = await runMeshBatchInWaves(targets, async target => {
      cancel = true
      return { status: 'observed' as const, task_id: target.device_id }
    }, () => cancel)
    expect(partial.status).toBe('cancelled')
    expect(partial.items.map(item => item.device_id)).toEqual(['11', '12'])
    expect(runTarget).toHaveBeenCalledTimes(3)
  })
})

describe('confirmed mature MESH private admission',()=>{
  const siteId='9',launchId='a'.repeat(32)
  const selected=targets[1]!
  function fixtures(target=selected){
    const saved={...target,site_id:siteId,configured:true,unreadable:false,scope_key:'saved'}
    const scope={...target,site_id:siteId,launch_id:launchId,source_id:'1',generation_id:'2',local_device_id:'3'}
    const prepared={scope,provide:vi.fn(async()=> 'accepted' as const),provideSaved:vi.fn(async()=> 'accepted' as const),
      cancel:vi.fn(async():Promise<'cancelled'|'unconfirmed'>=> 'cancelled'),recover:vi.fn(async(_allowPrepared?:boolean)=>false),collect:vi.fn(async()=>({status:'observed' as const,task_id:target.device_id,session_id:target.address_id,count:1,raw_receipt_sha256:'a'.repeat(64)}))}
    const owned={siteId,launchId,localSshStatus:vi.fn(async()=>saved),prepareRuntimeCollection:vi.fn(async()=>prepared)}
    return {owned,prepared,saved}
  }
  it.each(['mr-mesh-link','ac-mesh-link'] as const)('checks exact selected role/IP and only its saved credential (%s)',async operation=>{
    for(const changed of [{role:'PRIMARY' as const},{address:'192.0.2.99'},{configured:false},{unreadable:true}]){
      const f=fixtures()
      f.owned.localSshStatus.mockResolvedValue({...f.saved,...changed})
      expect(await runConfirmedSwitchTarget(operation,selected,f.owned,()=>true)).toEqual({status:'failed',reason:'role' in changed||'address' in changed?'target_changed':'saved_credential_unavailable'})
      expect(f.owned.prepareRuntimeCollection).not.toHaveBeenCalled()
      expect(f.prepared.collect).not.toHaveBeenCalled()
    }
    const drift=fixtures()
    drift.prepared.scope={...drift.prepared.scope,address:'192.0.2.100'}
    expect(await runConfirmedSwitchTarget(operation,selected,drift.owned,()=>true)).toEqual({status:'failed',reason:'target_changed'})
    expect(drift.prepared.cancel).toHaveBeenCalledOnce()
    expect(drift.prepared.provideSaved).not.toHaveBeenCalled()
    const exact=fixtures()
    expect(await runConfirmedSwitchTarget(operation,selected,exact.owned,()=>true)).toMatchObject({status:'observed'})
    expect(exact.prepared.provideSaved).toHaveBeenCalledExactlyOnceWith(exact.saved)
    expect(exact.prepared.provide).not.toHaveBeenCalled()
  })
  it('passes the real single Main preparation fence before the second live capture',async()=>{
    const native=createPersistentNativeCollectionScope()
    const first=fixtures(targets[0]!),second=fixtures(targets[1]!)
    let active=0,max=0,release!:()=>void
    const gate=new Promise<void>(resolve=>{release=resolve})
    const activeSessions:string[]=[]
    for(const f of [first,second]){
      f.prepared.collect.mockImplementation(async()=>{
        active++;max=Math.max(max,active)
        activeSessions.push(f.saved.device_id)
        if(active===2)release()
        await gate
        active--
        return {status:'observed',task_id:f.saved.device_id,session_id:f.saved.address_id,count:1,raw_receipt_sha256:'a'.repeat(64)}
      })
    }
    const timer=setTimeout(release,500)
    try{
      const result=await runMeshBatchInWaves(targets.slice(0,2),async(target,admitted)=>{
        const f=target.device_id===targets[0]!.device_id?first:second
        const ticket=native.reserve(target.device_id,{operation:'mr-mesh-link',addressId:target.address_id})
        const pending=runConfirmedSwitchTarget('mr-mesh-link',target,f.owned,()=>true,recover=>{
          ticket.captureStarted(recover);admitted?.()
        })
        ticket.attach(pending)
        let status:'observed'|'raw_only'|'failed'|'cancelled'|'unconfirmed'='unconfirmed'
        try{const result=await pending;status=result.status;return result}
        finally{ticket.finish(status)}
      },()=>false,true)
      expect(result.status).toBe('completed')
      expect(activeSessions).toEqual(['11','12'])
      expect(max).toBe(2)
      expect(native.busyForFile()).toBe(false)
    }finally{clearTimeout(timer)}
  })
  it('binds the original prepared credential cancellation recovery before any capture',async()=>{
    const f=fixtures()
    f.prepared.scope={...f.prepared.scope,address:'192.0.2.99'}
    f.prepared.cancel.mockResolvedValue('unconfirmed')
    const native=createPersistentNativeCollectionScope()
    const context={operation:'mr-mesh-link',addressId:selected.address_id}
    const ticket=native.reserve(selected.device_id,context)
    const capture=vi.fn()
    const pending=runConfirmedSwitchTarget('mr-mesh-link',selected,f.owned,()=>true,capture,recover=>ticket.bindPreparedRecovery(recover))
    ticket.attach(pending)
    const result=await pending
    ticket.finish(result.status)
    expect(result).toEqual({status:'unconfirmed',reason:'target_changed'})
    expect(capture).not.toHaveBeenCalled()
    expect(f.prepared.collect).not.toHaveBeenCalled()
    expect(f.prepared.provideSaved).not.toHaveBeenCalled()
    expect(native.busyForFile()).toBe(true)
    expect(await native.recover(selected.device_id,{...context,addressId:'999'})).toBe(false)
    expect(f.prepared.recover).not.toHaveBeenCalled()
    expect(await native.recover(selected.device_id,context)).toBe(false)
    expect(native.busyForFile()).toBe(true)
    f.prepared.recover.mockResolvedValue(true)
    expect(await native.recover(selected.device_id,context)).toBe(true)
    expect(f.prepared.recover).toHaveBeenCalledWith(true)
    expect(native.busyForFile()).toBe(false)
  })
  it('cancels not-yet-prepared targets without misreporting prior unconfirmed drain as cancelled',async()=>{
    let stop=false
    const runTarget=vi.fn(async()=>{stop=true;return {status:'unconfirmed' as const}})
    const result=await runMeshBatchInWaves(targets,runTarget,()=>stop,true)
    expect(runTarget).toHaveBeenCalledTimes(1)
    expect(result).toMatchObject({status:'unconfirmed',items:[{device_id:'11',status:'unconfirmed'}]})
  })
})
