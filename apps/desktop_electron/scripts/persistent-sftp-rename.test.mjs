import test from 'node:test'
import assert from 'node:assert/strict'
import {renameNativeSftpFile} from './persistent-sftp-rename.mjs'

test('user confirms exact current SSH endpoint and only one private no-body file rename',async()=>{
  const session={session_handle:9,device_id:12,address_id:13,role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN'}
  const scope={site_id:'7',launch_id:'a'.repeat(32)}
  const calls=[],prepared=[]
  const owned={siteId:'7',launchId:scope.launch_id,baseUrl:'http://127.0.0.1:18881',token:'b'.repeat(48),runtimeTerminalEnabled:true,
    async prepareRuntimeSftpRename(...args){prepared.push(args);return {requestId:'c'.repeat(32),scope:{session,source:'/home/old.bin',target:'/home/new folder'}}}}
  const fetchImpl=async(url,options)=>{
    calls.push([url,options])
    return new Response(JSON.stringify(url.includes('/rename?')?{...scope,status:'renamed',remote_path:'/home/new folder'}:{...scope,sessions:[session]}),
       {headers:{'cache-control':'no-store','content-type':'application/json'}})
  }
  const base={owned,handle:'9',remoteSource:'/home/old.bin',name:'new folder',isCurrent:()=>true,fetchImpl}
  assert.equal(await renameNativeSftpFile({...base,confirm:async()=>false}),'cancelled')
  assert.equal(prepared.length,0)
  assert.equal(calls.length,1)
  assert.equal(await renameNativeSftpFile({...base,name:'../bad',confirm:async()=>{throw Error('must not confirm')}}),'failed')
  assert.equal(calls.length,1)
  assert.equal(await renameNativeSftpFile({...base,confirm:async value=>{
    assert.deepEqual(value,{remoteSource:'/home/old.bin',remotePath:'/home/new folder',address:'192.0.2.1',role:'BACKUP'});return true
  }}),'renamed')
  assert.deepEqual(prepared,[['9','/home/old.bin','new folder']])
  assert.equal(calls.length,3)
  const [url,request]=calls.at(-1)
  assert.match(url,/sessions\/9\/sftp\/rename\?site_id=7&requested_launch_id=/)
  assert.equal(request.method,'POST')
  assert.equal(request.body,undefined)
  assert.equal(request.headers['X-NetConsole-Sftp-Rename-Request'],'c'.repeat(32))
  assert.equal(request.headers['X-NetConsole-Session'],owned.token)
  const changed={...owned,prepareRuntimeSftpRename:async()=>({requestId:'d'.repeat(32),scope:{source:'/home/old.bin',session:{...session,role:'PRIMARY'},target:'/home/new folder'}})}
  assert.equal(await renameNativeSftpFile({...base,owned:changed,confirm:async()=>true}),'failed')
  assert.equal(calls.length,4)
})
