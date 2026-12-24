import { test } from 'node:test'
import assert from 'node:assert/strict'
import { runCopyRecovery, runSelectedStoppedCopy } from './persistent-copy-recovery-action.mjs'

const paths = { source: 'D:\\backup\\Data', manifest: 'E:\\source.manifest.json', destination: 'E:\\recovered' }
const target = paths.destination + '\\NetConsole-V2-recovered-9-0123456789abcdef'

function fixture({ preview, output = 'saved', confirmation = true } = {}) {
  const calls = []
  const reports = []
  let ready = true
  const prepared = {
    siteId: '9', target, manifestSha256: 'f'.repeat(64),
    async run() {
      calls.push('run')
      if (output instanceof Error) throw output
      return output
    },
  }
  const options = {
    isCurrent: () => ready,
    async choose(kind) { calls.push(kind); return paths[kind] },
    async prepare(...args) {
      calls.push(['prepare', ...args])
      if (preview instanceof Error) throw preview
      return preview ?? prepared
    },
    async confirm(value) {
      assert.equal(value, prepared)
      calls.push('confirm')
      return confirmation
    },
    async report(value) { reports.push(value) },
  }
  return { calls, reports, options, invalidate: () => { ready = false } }
}

test('recovery reports verified result and the exact destination and source sidecar after one confirmed apply', async () => {
  const { calls, reports, options } = fixture()
  assert.equal(await runCopyRecovery(options), 'saved')
  assert.deepEqual(calls, ['source','manifest','destination',['prepare',paths.source,paths.manifest,paths.destination],'confirm','run'])
  assert.equal(reports.length,1)
  assert.equal(reports[0].type,'info')
  assert.match(reports[0].message,/恢复副本已完整核验/)
  assert.match(reports[0].message,/尚未打开副本，不恢复采集权限/)
  assert.equal(reports[0].detail,`恢复目标：${target}\n同级源清单：${target}.manifest.json`)
})

for (const [preview, status, phrase] of [
  ['exists','exists',/已存在，不会覆盖/],
  ['failed','failed',/未执行恢复/],
  ['unconfirmed','unconfirmed',/预检未确认，未执行恢复/],
  [new Error('preview disconnected'),'failed',/预检未完成，未执行恢复/],
]) test(`preview ${String(preview)} never confirms or applies`, async () => {
  const { calls, reports, options } = fixture({preview})
  assert.equal(await runCopyRecovery(options),status)
  assert.equal(calls.includes('confirm'),false)
  assert.equal(calls.includes('run'),false)
  assert.equal(reports.length,1)
  assert.equal(reports[0].type,'warning')
  assert.match(reports[0].message,phrase)
})

for(const output of ['unconfirmed',new Error('after sidecar write')]) test(`apply ${String(output)} visibly preserves uncertain evidence without retry`,async()=>{
  const {calls,reports,options}=fixture({output})
  assert.equal(await runCopyRecovery(options),'unconfirmed')
  assert.equal(calls.filter(call=>call==='run').length,1)
  assert.equal(reports[0].type,'warning')
  assert.match(reports[0].message,/尚未确认|未确认/)
  assert.match(reports[0].message,/不要重复执行/)
  assert.ok(reports[0].detail.includes(target+'.manifest.json'))
})

test('declining, cancelling chooser or replacing active catalog cannot run recovery', async()=>{
  const refused=fixture({confirmation:false})
  assert.equal(await runCopyRecovery(refused.options),'cancelled')
  assert.equal(refused.calls.includes('run'),false)
  assert.deepEqual(refused.reports,[])
  const cancelled=fixture()
  cancelled.options.choose=async()=>undefined
  assert.equal(await runCopyRecovery(cancelled.options),'cancelled')
  assert.deepEqual(cancelled.calls,[])
  const replaced=fixture()
  replaced.options.confirm=async()=>{replaced.invalidate();return true}
  assert.equal(await runCopyRecovery(replaced.options),'cancelled')
  assert.equal(replaced.calls.includes('run'),false)
  assert.deepEqual(replaced.reports,[])
})

test('precondition or pre-existing target from apply remain distinct from successful restoration', async()=>{
  for(const output of ['failed','exists']){
    const {calls,reports,options}=fixture({output})
    assert.equal(await runCopyRecovery(options),output)
    assert.equal(calls.filter(call=>call==='run').length,1)
    assert.equal(reports[0].type,'warning')
    assert.match(reports[0].message, output==='exists'?/无覆盖/:/未确认恢复成功/)
  }
})

function stoppedCopyFixture({ preview, output = 'saved', owner = 'stopped', confirmation = true } = {}) {
  const calls = []
  const reports = []
  const prepared = { target, async run() {
    calls.push('run')
    if(output instanceof Error) throw output
    return output
  } }
  const options = {
    isCurrent:()=>true, isWindowAlive:()=>true,
    async choose(){calls.push('choose');return paths.destination},
    async prepare(destination){
      assert.equal(destination,paths.destination)
      calls.push('prepare')
      if(preview instanceof Error) throw preview
      return preview ?? prepared
    },
    async confirm(value){assert.equal(value,prepared);calls.push('confirm');return confirmation},
    async report(value){calls.push('report');reports.push(value)},
    async getBackendStatus(){calls.push('status');return {state:owner}},
    closeWindow(){calls.push('close')},
  }
  return { calls,reports,options }
}

test('selected stopped backup reports exact copied Data and original manifest before closing',async()=>{
  const {calls,reports,options}=stoppedCopyFixture()
  assert.equal(await runSelectedStoppedCopy(options),'saved')
  assert.deepEqual(calls,['choose','prepare','confirm','run','report','close'])
  assert.equal(reports[0].type,'info')
  assert.equal(reports[0].detail,`Data 复制目标：${target}\n同级源清单：${target}.manifest.json`)
})

test('selected stopped backup preflight never stops or closes on failure or uncertainty',async()=>{
  for (const [preview,status] of [['failed','failed'],['unconfirmed','unconfirmed'],[new Error('preview timeout'),'failed']]){
    const {calls,reports,options}=stoppedCopyFixture({preview})
    assert.equal(await runSelectedStoppedCopy(options),status)
    assert.deepEqual(calls,['choose','prepare','report'])
    assert.match(reports[0].message,/未发出停止或复制指令/)
  }
})

test('a selected stopped copy that rejected the run leaves an independently proven ready backend alone',async()=>{
  const {calls,reports,options}=stoppedCopyFixture({output:'failed',owner:'ready'})
  assert.equal(await runSelectedStoppedCopy(options),'failed')
  assert.deepEqual(calls,['choose','prepare','confirm','run','status','report'])
  assert.match(reports[0].message,/后端仍就绪/)
  assert.match(reports[0].message,/不会额外关闭/)
})

test('selected stopped copy with failed or uncertain result after stop preserves evidence and normal close',async()=>{
  for(const output of ['failed','exists','unconfirmed',new Error('after copy publication')]){
    const {calls,reports,options}=stoppedCopyFixture({output})
    const status=typeof output==='string'?output:'unconfirmed'
    assert.equal(await runSelectedStoppedCopy(options),status)
    assert.equal(calls.filter(x=>x==='run').length,1)
    assert.equal(calls.at(-1),'close')
    assert.equal(reports[0].type,'warning')
    assert.ok(reports[0].detail.includes(target+'.manifest.json'))
    if(status==='unconfirmed')assert.match(reports[0].message,/不要重复执行/)
  }
})

test('selected stopped copy decline does not request stop',async()=>{
  const {calls,reports,options}=stoppedCopyFixture({confirmation:false})
  assert.equal(await runSelectedStoppedCopy(options),'cancelled')
  assert.deepEqual(calls,['choose','prepare','confirm'])
  assert.deepEqual(reports,[])
})
