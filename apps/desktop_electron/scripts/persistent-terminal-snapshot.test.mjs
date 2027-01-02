import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,readFile,writeFile,readdir,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {createServer} from 'node:http'
import {saveNativeTerminalSnapshot} from './persistent-terminal-snapshot.mjs'

test('screen snapshot requires exact live owner, explicit confirmation, local new txt and no terminal input/output fetch',async()=>{
  const root=await mkdtemp(join(tmpdir(),'nc-terminal-snapshot-'))
  const owned={runtimeTerminalEnabled:true,siteId:'7',launchId:'a'.repeat(32),token:'b'.repeat(32)}
  const actual={session_handle:9,device_id:12,address_id:13,role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN'}
  let closed=false,calls=0,prompts=0
  const server=createServer((req,res)=>{
    assert.equal(req.headers['x-netconsole-session'],owned.token)
    assert.equal(req.method,'GET')
    const path=new URL(req.url,'http://127.0.0.1')
    assert.equal(path.pathname,'/api/v2/integer/terminal/sessions')
    assert.equal(path.searchParams.get('site_id'),owned.siteId)
    assert.equal(path.searchParams.get('requested_launch_id'),owned.launchId)
    calls++
    res.writeHead(200,{'Cache-Control':'no-store','Content-Type':'application/json'})
    res.end(JSON.stringify({site_id:owned.siteId,launch_id:owned.launchId,sessions:closed?[]:[actual,{...actual,session_handle:10,device_id:99}]}))
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  owned.baseUrl='http://127.0.0.1:'+server.address().port
  const request={siteId:owned.siteId,launchId:owned.launchId,handle:'9',deviceId:'12',addressId:'13',role:'BACKUP',protocol:'SSH',text:'设备版本\n显示文本',truncated:true}
  const target=join(root,'screen.txt')
  const options={owned,request,isCurrent:()=>true,confirm:async selection=>{
    prompts++;assert.deepEqual(selection,{address:actual.address,role:'BACKUP',protocol:'SSH',truncated:true});return true
  },choose:async name=>{assert.equal(name,'NetConsole-terminal-buffer.txt');return {canceled:false,filePath:target}}}
  try{
    assert.equal(await saveNativeTerminalSnapshot({...options,request:{...request,siteId:'8'}}),'failed')
    assert.equal(await saveNativeTerminalSnapshot({...options,request:{...request,text:'\x1b[99h'}}),'failed')
    assert.equal(await saveNativeTerminalSnapshot({...options,request:{...request,text:'x'.repeat(1024*1024+1)}}),'failed')
    assert.equal(calls,0)
    assert.equal(await saveNativeTerminalSnapshot({...options,request:{...request,deviceId:'99'}}),'failed')
    assert.equal(prompts,0)
    assert.equal(await saveNativeTerminalSnapshot({...options,confirm:async()=>false,choose:async()=>assert.fail('cancel must not choose')}),'cancelled')
    assert.equal(await saveNativeTerminalSnapshot({...options,choose:async()=>({canceled:true})}),'cancelled')
    assert.equal(await saveNativeTerminalSnapshot({...options,choose:async()=>({canceled:false,filePath:join(root,'script.cmd')})}),'failed')
    assert.equal(await saveNativeTerminalSnapshot({...options,choose:async()=>{closed=true;return {canceled:false,filePath:join(root,'closed.txt')}}}),'failed')
    closed=false
    assert.equal(await saveNativeTerminalSnapshot(options),'saved')
    const result=await readFile(target,'utf8')
    assert.match(result,/非完整会话日志/)
    assert.match(result,/截断/)
    assert.ok(result.endsWith(request.text))
    await writeFile(target,'keep original')
    assert.equal(await saveNativeTerminalSnapshot(options),'exists')
    assert.equal(await readFile(target,'utf8'),'keep original')
    assert.deepEqual(await readdir(root),['screen.txt'])
  }finally{server.close();server.closeAllConnections();await rm(root,{recursive:true,force:true})}
})
