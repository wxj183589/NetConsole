import assert from 'node:assert/strict'
import {test} from 'node:test'
import {createServer} from 'node:http'
import {createHash} from 'node:crypto'
import {mkdtemp,writeFile,readFile,readdir,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {saveNativeConfigExport,validateNativeConfigExport} from './persistent-config-export.mjs'

test('batch config export accepts only same-address distinct integer snapshots',()=>{
  const request={kind:'batch',format:'zip',selections:[
    {deviceId:'9',addressId:'6',taskId:'13',configType:'running'},
    {deviceId:'9',addressId:'6',taskId:'14',configType:'saved'},
  ]}
  assert.deepEqual(validateNativeConfigExport(request),request)
  assert.throws(()=>validateNativeConfigExport({...request,selections:[...request.selections,
    {deviceId:'10',addressId:'6',taskId:'15',configType:'running'}]}))
  assert.throws(()=>validateNativeConfigExport({...request,selections:[request.selections[0],request.selections[0]]}))
})

test('exact local config snapshot and comparison exports refuse existing file and wrong response proof',async()=>{
  const root=await mkdtemp(join(tmpdir(),'netconsole-config-export-'))
  const site='8',launch='a'.repeat(32),token='synthetic-token'
  const snapshot={deviceId:'9',addressId:'6',taskId:'13',configType:'running'}
  const right={deviceId:'9',addressId:'6',taskId:'14',configType:'saved'}
  let calls=0,wrong=false
  const server=createServer((req,res)=>{
    calls++
    const url=new URL(req.url,'http://localhost'),q=url.searchParams
    if(req.headers['x-netconsole-session']!==token||q.get('site_id')!==site||q.get('requested_launch_id')!==launch){res.writeHead(403).end();return}
    const comparison=url.pathname.endsWith('/compare/export')
    const keys={kind:comparison?'comparison':'snapshot',site_id:site,launch_id:launch,device_id:q.get('device_id'),
      address_id:q.get('address_id'),task_id:comparison?q.get('task_id'):url.pathname.split('/').at(-2),config_type:q.get('config_type'),format:q.get('format')}
    if(comparison)for(const key of ['right_device_id','right_address_id','right_task_id','right_config_type'])keys[key]=q.get(key)
    const key=createHash('sha256').update(JSON.stringify(Object.fromEntries(Object.entries(keys).sort(([a],[b])=>a<b?-1:a>b?1:0)))).digest('hex')
    const payload=Buffer.from(comparison?'{"comparison":"synthetic difference"}':'synthetic config text')
    res.setHeader('Cache-Control','no-store');res.setHeader('Content-Type',comparison?'application/json':'text/plain')
    res.setHeader('Content-Length',String(payload.length));res.setHeader('X-NetConsole-Content-Sha256',createHash('sha256').update(payload).digest('hex'))
    res.setHeader('X-NetConsole-Config-Export-Key',wrong?'0'.repeat(64):key);res.end(payload)
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  try{
    const owned={siteId:site,launchId:launch,token,baseUrl:'http://127.0.0.1:'+server.address().port,
      runtimeCollectionOperations:['config-snapshot'],copyReadonly:false}
    const target=join(root,'snapshot.txt'),comp=join(root,'comparison.json'),bad=join(root,'bad.txt')
    const args={owned,isCurrent:()=>true,request:{kind:'snapshot',snapshot,format:'txt'}}
    assert.equal(await saveNativeConfigExport({...args,choose:async()=>({canceled:true})}),'cancelled')
    assert.equal(calls,0)
    await writeFile(target,'existing original')
    assert.equal(await saveNativeConfigExport({...args,choose:async()=>({canceled:false,filePath:target})}),'exists')
    assert.equal(calls,0);assert.equal(await readFile(target,'utf8'),'existing original')
    const clean=join(root,'fresh.txt')
    assert.equal(await saveNativeConfigExport({...args,choose:async()=>({canceled:false,filePath:clean})}),'saved')
    assert.equal(await readFile(clean,'utf8'),'synthetic config text')
    assert.equal(await saveNativeConfigExport({...args,request:{kind:'comparison',left:snapshot,right,format:'json'},
      choose:async()=>({canceled:false,filePath:comp})}),'saved')
    assert.equal(await readFile(comp,'utf8'),'{"comparison":"synthetic difference"}')
    wrong=true
    assert.equal(await saveNativeConfigExport({...args,choose:async()=>({canceled:false,filePath:bad})}),'failed')
    assert.deepEqual((await readdir(root)).sort(),['comparison.json','fresh.txt','snapshot.txt'])
  }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await rm(root,{recursive:true})}
})
