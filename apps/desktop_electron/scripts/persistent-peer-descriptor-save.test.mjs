import {test} from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,readFile,readdir,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {savePeerDescriptor} from './persistent-peer-descriptor-save.mjs'

test('explicit descriptor save is scoped, exclusive and bounded; cancellation and drift never publish',async()=>{
  const folder=await mkdtemp(join(tmpdir(),'nc-peer-save-'))
  try{
    const owned={siteId:'8',launchId:'a'.repeat(32)}
    const descriptor={kind:'netconsole-v2-peer-source',schema:1,site_id:'8',source_id:'2',generation_id:'1',name:'local-collector:现场',static_snapshot_sha256:'b'.repeat(64)}
    const request={siteId:owned.siteId,launchId:owned.launchId,descriptor}
    const target=join(folder,'descriptor.json')
    let current=true,choices=0
    const choose=async()=>{choices++;return {filePath:target,canceled:false}}
    const save=(value=request,dialog=choose)=>savePeerDescriptor({owned,request:value,isCurrent:()=>current,choose:dialog})
    for(const value of [{...request,launchId:'c'.repeat(32)},{...request,descriptor:{...descriptor,source_id:'9223372036854775808'}},{...request,descriptor:{...descriptor,name:'local-collector:x\n'}},{...request,descriptor:{...descriptor,secret:'x'}},{...request,descriptor:{...descriptor,kind:'other'}}]){
      assert.equal(await save(value),'failed')
    }
    assert.equal(choices,0)
    assert.equal(await save(request,async()=>({canceled:true})),'cancelled')
    assert.equal(await save(request,async()=>{current=false;return {filePath:target,canceled:false}}),'failed')
    current=true
    assert.deepEqual(await readdir(folder),[])
    assert.equal(await save(),'saved')
    assert.deepEqual(JSON.parse(await readFile(target,'utf8')),descriptor)
    assert.equal(await save(),'exists')
    const mapping={kind:'netconsole-v2-peer-device-review',schema:1,site_id:'8',source_id:'2',generation_id:'1',source_name:'local-collector:现场',remote_device_id:'21',review:{name:'AP',kind:'fit_ap',addresses:{PRIMARY:'192.0.2.1',BACKUP:'2001:db8::1'}}}
    const mapped=join(folder,'mapping.json')
    assert.equal(await save({...request,descriptor:mapping},async()=>({filePath:mapped,canceled:false})),'saved')
    assert.deepEqual(JSON.parse(await readFile(mapped,'utf8')),mapping)
    assert.equal(await save({...request,descriptor:{...mapping,review:{...mapping.review,addresses:{OTHER:'192.0.2.1'}}}}),'failed')
  }finally{await rm(folder,{recursive:true,force:true})}
})
