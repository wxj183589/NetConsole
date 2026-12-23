import assert from 'node:assert/strict'
import test from 'node:test'
import { PassThrough } from 'node:stream'
import { EventEmitter } from 'node:events'
import { runPersistentFirstImport } from './persistent-first-run.mjs'

function fixture(mode='created'){
  const requests=[]
  const spawnChild=(exe,args,opts)=>{
    assert.deepEqual(args,['-B','-m','netconsole.backend.v2_product_first_run'])
    assert.equal(opts.env.NETCONSOLE_RUNTIME_MODE,'desktop-development')
    const child=new EventEmitter(); child.stdin=new PassThrough();child.stdout=new PassThrough()
    let buffer=''
    child.stdin.on('data',chunk=>{
      buffer+=chunk
      while(buffer.includes('\n')){
        const i=buffer.indexOf('\n'),message=JSON.parse(buffer.slice(0,i));buffer=buffer.slice(i+1)
        requests.push(message)
        if(message.command==='preview-first-import'||message.command==='preview-first-empty'){
          const blank=message.command==='preview-first-empty'
          child.stdout.write(JSON.stringify({event:'preview',preview_id:'a'.repeat(32),preview:{
            site_id:blank?1:55,display_name:blank?message.display_name:'Imported line',devices:blank?0:1,organizations:blank?1:2,
            source_snapshot_sha256:blank?null:'1'.repeat(64),installed_snapshot_sha256:'2'.repeat(64),
            target:'D:\\Business\\NetConsoleData-v2',
          }})+'\n')
        }else{
          assert.equal(message.preview_id,'a'.repeat(32))
          const event=message.command==='cancel-first-import'?'cancelled':mode
          child.stdout.end(JSON.stringify({event})+'\n')
          queueMicrotask(()=>child.emit('close',event==='failed'?1:0,null))
        }
      }
    })
    return child
  }
  const approval={operatorDirectory:'/native/operator',pythonExecutable:'/fixed/python',backendSourceRoot:'/fixed/src'}
  const options={spawnChild,choosePackage:async()=>({canceled:false,filePaths:['D:\\Downloads\\Static.json']}),
    chooseParent:async()=>({canceled:false,filePaths:['D:\\Business']})}
  return {approval,options,requests}
}

test('first native product bootstrap needs exact two-step Main selection and confirmation',async()=>{
  const {approval,options,requests}=fixture()
  assert.equal(await runPersistentFirstImport(approval,{...options,confirm:async offer=>{
    assert.equal(offer.display_name,'Imported line');assert.equal(requests.length,1);return true
  }}),'created')
  assert.deepEqual(requests,[{command:'preview-first-import',data_parent:'D:\\Business',package:'D:\\Downloads\\Static.json'},
    {command:'confirm-first-import',preview_id:'a'.repeat(32)}])
})
test('cancel is not approval and failed publication is unconfirmed, never automatic retry',async()=>{
  const cancelled=fixture()
  assert.equal(await runPersistentFirstImport(cancelled.approval,{...cancelled.options,confirm:async()=>false}),'cancelled')
  assert.equal(cancelled.requests[1].command,'cancel-first-import')
  const failed=fixture('failed')
  assert.equal(await runPersistentFirstImport(failed.approval,{...failed.options,confirm:async()=>true}),'unconfirmed')
  assert.equal(failed.requests.length,2)
})

test('blank first site needs only a name, exact folder and confirmation, not a package',async()=>{
  const {approval,options,requests}=fixture()
  const {choosePackage,...rest}=options
  assert.equal(await runPersistentFirstImport(approval,{...rest,chooseName:async()=> 'Blank first line',confirm:async offer=>{
    assert.equal(offer.site_id,1);assert.equal(offer.devices,0);assert.equal(offer.organizations,1)
    assert.equal(offer.source_snapshot_sha256,null);return true
  }}),'created')
  assert.deepEqual(requests,[{command:'preview-first-empty',data_parent:'D:\\Business',display_name:'Blank first line'},
    {command:'confirm-first-import',preview_id:'a'.repeat(32)}])
  const both=fixture()
  assert.equal(await runPersistentFirstImport(both.approval,{...both.options,chooseName:async()=> 'Blank first line',confirm:async()=>true}),'failed')
  assert.equal(both.requests.length,0)
})
