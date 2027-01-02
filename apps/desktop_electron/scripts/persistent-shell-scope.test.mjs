import assert from 'node:assert/strict'
import test from 'node:test'
import { createPersistentShellScope, createPersistentNativeCollectionScope, finishPersistentNativeCollection } from './persistent-shell-scope.mjs'

test('persistent shell accepts only exact initial owned frame and same frame SPA history updates', () => {
  const origin = 'http://127.0.0.1:50001'
  const target = origin + '/network/devices?persistent_catalog=1&v2_product=1'
  const frame = { url: target }
  const contents = { mainFrame: frame }
  let destroyed = false
  const window = { isDestroyed: () => destroyed, webContents: contents }
  const trusted = event => event.sender === contents && event.senderFrame === contents.mainFrame
    && new URL(event.senderFrame.url).origin === origin
  const scope = createPersistentShellScope(window, target, trusted)
  const event = { sender: contents, senderFrame: frame }
  frame.url = origin + '/tasks'
  assert.equal(scope.bindRuntime(event), false)
  frame.url = target
  assert.equal(scope.allowed(event), false)
  assert.equal(scope.bindRuntime({ sender: {}, senderFrame: frame }), false)
  assert.equal(scope.bindRuntime({ sender: contents, senderFrame: { url: target } }), false)
  assert.equal(scope.bindRuntime(event), true)
  frame.url = origin + '/tasks'
  assert.equal(scope.bindRuntime(event), true)
  assert.equal(scope.allowed(event), true)
  frame.url = 'http://127.0.0.1:50002/tasks'
  assert.equal(scope.allowed(event), false)
  frame.url = target
  contents.mainFrame = { url: target }
  assert.equal(scope.bindRuntime({ sender: contents, senderFrame: contents.mainFrame }), false)
  contents.mainFrame = frame
  destroyed = true
  assert.equal(scope.allowed(event), false)
})

test('ordinary native HTTP captures release only prompt lock and retain independent device ownership', async () => {
  const scope = createPersistentNativeCollectionScope()
  let finishA, finishB
  const a = scope.reserve('11')
  a.attach(new Promise(resolve => { finishA = resolve }))
  assert.equal(scope.busyForFile(), true)
  assert.throws(() => scope.reserve('33'), /凭据操作/)
  a.captureStarted()
  assert.throws(() => scope.reserve('11'), /设备采集/)
  const b = scope.reserve('33')
  b.attach(new Promise(resolve => { finishB = resolve }))
  b.captureStarted()
  assert.throws(() => scope.reserve('44'), /设备采集/)
  let drained = false
  const draining = scope.drainHttp().then(() => { drained = true })
  finishA('observed')
  a.finish('observed')
  await Promise.resolve()
  assert.equal(drained, false)
  assert.equal(scope.busyForFile(), true)
  finishB('raw_only')
  b.finish('raw_only')
  await draining
  assert.equal(scope.busyForFile(), false)
})

test('unconfirmed native result parks exact device and still blocks destructive file/close handoff', async () => {
  const scope = createPersistentNativeCollectionScope()
  const rejected = scope.reserve('11')
  rejected.finish('unconfirmed')
  assert.equal(scope.busyForFile(), true)
  assert.throws(() => scope.reserve('11'), /设备采集/)
  const independent = scope.reserve('33')
  const failed = Promise.reject(new Error('transport uncertain'))
  independent.attach(failed)
  independent.captureStarted()
  await scope.drainHttp() // HTTP settlement is not a native drain proof.
  independent.finish('unconfirmed')
  assert.equal(scope.busyForFile(), true)
  assert.throws(() => scope.reserve('44'), /设备采集/)
  const newWindow = createPersistentNativeCollectionScope()
  assert.equal(newWindow.busyForFile(), false) // Outer launch must independently prove prior close.
})

test('a confirmed pre-dispatch rejection releases its slot, but failed HTTP is not native drain evidence', () => {
  const scope = createPersistentNativeCollectionScope()
  const rejected = scope.reserve('11')
  rejected.finish('failed')
  assert.equal(scope.busyForFile(), false)
  const started = scope.reserve('11')
  started.captureStarted()
  started.finish('failed')
  assert.equal(scope.busyForFile(), true)
  assert.throws(() => scope.reserve('11'), /设备采集/)
})

test('native collection completion keeps post-reserve FIT-AP errors fenced until exact recovery proves drain', async () => {
  const scope = createPersistentNativeCollectionScope()
  const context = { operation: 'fit-ap', addressId: '22' }
  const other = scope.reserve('33', context)
  assert.throws(() => scope.reserve('11', context), /凭据操作/)
  other.finish('failed')
  assert.equal(scope.busyForFile(), false)

  const admitted = scope.reserve('11', context)
  let recoveryProof = false
  admitted.bindPreparedRecovery(async () => recoveryProof)
  const pending = Promise.reject(new Error('private action response lost'))
  admitted.attach(pending)
  const result = await finishPersistentNativeCollection(admitted, pending, true)
  assert.deepEqual(result, { status: 'unconfirmed' })
  assert.equal(scope.busyForFile(), true)
  assert.throws(() => scope.reserve('11', context), /设备采集/)
  assert.equal(await scope.recover('11', { ...context, addressId: '23' }), false)
  assert.equal(await scope.recover('11', context), false)
  assert.equal(scope.busyForFile(), true)
  recoveryProof = true
  assert.equal(await scope.recover('11', context), true)
  assert.equal(scope.busyForFile(), false)
  scope.reserve('11', context).finish('failed')
})

test('only the original exact token-bound recovery closure clears its uncertain device', async () => {
  const scope = createPersistentNativeCollectionScope()
  const context = {operation:'fit-ap',addressId:'22'}
  const admitted = scope.reserve('11',context)
  let calls = 0, confirm, waitForProof = false
  admitted.captureStarted(async () => {
    calls++
    return waitForProof ? new Promise(resolve=>{confirm=resolve}) : false
  })
  admitted.finish('unconfirmed')
  assert.equal(await scope.recover('11',{operation:'fit-ap',addressId:'23'}),false)
  assert.equal(await scope.recover('11',{operation:'switch-lldp',addressId:'22'}),false)
  assert.equal(calls,0)
  assert.equal(await scope.recover('11',context),false)
  assert.equal(scope.busyForFile(),true)
  waitForProof = true
  const recovery = scope.recover('11',context)
  await Promise.resolve()
  assert.equal(await scope.recover('11',context),false)
  let drained = false
  const waiting = scope.drainHttp().then(()=>{drained=true})
  assert.equal(drained,false)
  confirm(true)
  assert.equal(await recovery,true)
  await waiting
  assert.equal(scope.busyForFile(),false)
  const retry = scope.reserve('11',context)
  retry.finish('failed')
})

test('exact prepared recovery binds without claiming capture and remains fenced until proven',async()=>{
  const scope=createPersistentNativeCollectionScope()
  const context={operation:'mr-mesh-link',addressId:'22'}
  const prepared=scope.reserve('11',context)
  let proved=false,calls=0
  const proof=async()=>{calls++;return proved}
  prepared.bindPreparedRecovery(proof)
  assert.throws(()=>scope.reserve('33'),/凭据操作/)
  assert.throws(()=>prepared.bindPreparedRecovery(async()=>true),/scope changed/)
  prepared.finish('unconfirmed')
  assert.equal(scope.busyForFile(),true)
  assert.equal(await scope.recover('11',{operation:'ac-mesh-link',addressId:'22'}),false)
  assert.equal(await scope.recover('11',{operation:'mr-mesh-link',addressId:'23'}),false)
  assert.equal(calls,0)
  assert.equal(await scope.recover('11',context),false)
  assert.equal(scope.busyForFile(),true)
  proved=true
  assert.equal(await scope.recover('11',context),true)
  assert.equal(scope.busyForFile(),false)
  const next=scope.reserve('11',context)
  next.bindPreparedRecovery(proof)
  next.captureStarted(proof)
  next.finish('observed')
  assert.equal(scope.busyForFile(),false)
})

test('MR radio statistics recovery requires the original radio', async () => {
  const scope = createPersistentNativeCollectionScope()
  const context = { operation: 'mr-radio-statistics', addressId: '22', radio: 3 }
  const admitted = scope.reserve('11', context)
  let calls = 0
  admitted.bindPreparedRecovery(async () => {
    calls++
    return true
  })
  admitted.finish('unconfirmed')
  assert.equal(await scope.recover('11', { ...context, radio: 2 }), false)
  assert.equal(await scope.recover('11', { ...context, radio: undefined }), false)
  assert.equal(calls, 0)
  assert.equal(scope.busyForFile(), true)
  assert.equal(await scope.recover('11', context), true)
  assert.equal(calls, 1)
  assert.equal(scope.busyForFile(), false)
})
