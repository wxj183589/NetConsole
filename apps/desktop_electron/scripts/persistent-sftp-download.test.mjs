import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, writeFile, readFile, readdir, rm, rename, symlink } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createHash } from 'node:crypto'
import { createServer } from 'node:http'
import { saveNativeSftpDownload, createNativeSftpSavedReceipts } from './persistent-sftp-download.mjs'

test('native selected SFTP save authenticates exact local route and atomically refuses overwrite or corrupt payload', async()=>{
  const root=await mkdtemp(join(tmpdir(),'nc-v2-sftp-save-'))
  const payload=Buffer.from([0,1,255,2]);const digest=createHash('sha256').update(payload).digest('hex')
  let corrupt=false,calls=0
  const server=createServer((request,response)=>{
    calls++
    assert.equal(request.headers['x-netconsole-session'],'a'.repeat(32))
    const url=new URL(request.url,'http://127.0.0.1')
    assert.equal(url.pathname,'/api/v2/integer/terminal/sessions/7/sftp/download')
    assert.equal(url.searchParams.get('site_id'),'8');assert.equal(url.searchParams.get('requested_launch_id'),'b'.repeat(32))
    assert.equal(url.searchParams.get('remote_path'),'/home/test.bin')
    response.writeHead(200,{'Content-Length':payload.length,'Cache-Control':'no-store','X-NetConsole-Content-Sha256':corrupt?'0'.repeat(64):digest})
    response.end(payload)
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  const owned={runtimeTerminalEnabled:true,siteId:'8',launchId:'b'.repeat(32),token:'a'.repeat(32),baseUrl:'http://127.0.0.1:'+server.address().port}
  const target=join(root,'saved.bin')
  const options={owned,handle:'7',remotePath:'/home/test.bin',isCurrent:()=>true,choose:async name=>{
    assert.equal(name,'test.bin');return{canceled:false,filePath:target}
  }}
  try{
    await writeFile(target,'original')
    assert.equal(await saveNativeSftpDownload(options),'exists')
    assert.equal(calls,0);assert.equal(await readFile(target,'utf8'),'original')
    const fresh=join(root,'new.bin')
    const receipts=createNativeSftpSavedReceipts()
    let receipt
    assert.equal(await saveNativeSftpDownload({...options,choose:async()=>({canceled:false,filePath:fresh}),onPublished:proof=>{receipt=receipts.remember('7',proof)}}),'saved')
    const revealed=[]
    const show=path=>revealed.push(path)
    assert.equal(await receipts.reveal('7',receipt,()=>true,show),true)
    assert.deepEqual(revealed,[fresh])
    assert.equal(await receipts.reveal('8',receipt,()=>true,show),false)
    assert.equal(await receipts.reveal('7',fresh,()=>true,show),false)
    assert.equal(await receipts.reveal('7',receipt,()=>false,show),false)
    assert.equal(await createNativeSftpSavedReceipts().reveal('7',receipt,()=>true,show),false)
    await rename(fresh,fresh+'.old')
    if(process.platform!=='win32'){
      await symlink(fresh+'.old',fresh)
      assert.equal(await receipts.reveal('7',receipt,()=>true,show),false)
      await rm(fresh)
    }
    await writeFile(fresh,payload)
    assert.equal(await receipts.reveal('7',receipt,()=>true,show),false)
    assert.deepEqual(revealed,[fresh])
    await rm(fresh)
    await rename(fresh+'.old',fresh)
    assert.deepEqual(await readFile(fresh),payload)
    corrupt=true
    const failed=join(root,'failed.bin')
    assert.equal(await saveNativeSftpDownload({...options,choose:async()=>({canceled:false,filePath:failed})}),'failed')
    assert.equal(await saveNativeSftpDownload({...options,remotePath:'/home/../test.bin'}),'failed')
    assert.deepEqual((await readdir(root)).sort(),['new.bin','saved.bin'])
  }finally{server.close();server.closeAllConnections();await rm(root,{recursive:true,force:true})}
})
