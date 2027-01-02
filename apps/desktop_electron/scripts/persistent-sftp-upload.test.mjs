import assert from 'node:assert/strict'
import {test} from 'node:test'
import {mkdtemp,writeFile,rm,readFile} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {createServer} from 'node:http'
import {createHash} from 'node:crypto'
import {uploadNativeSftpFile} from './persistent-sftp-upload.mjs'

test('Main requires explicit selected file and target confirmation and verifies actual binary response',async()=>{
  const root=await mkdtemp(join(tmpdir(),'netconsole-sftp-upload-'))
  const local=join(root,'config.bin'),data=Buffer.from([0,1,2,255,10])
  await writeFile(local,data)
  const site='8',launch='a'.repeat(32),token='synthetic-token',requestId='b'.repeat(32)
  let uploads=[],preparations=0,confirmations=[]
  const session={session_handle:'1',device_id:'9',address_id:'6',role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN'}
  const server=createServer(async(req,res)=>{
    res.setHeader('Cache-Control','no-store')
    if(req.headers['x-netconsole-session']!==token){res.writeHead(403).end();return}
    const url=new URL(req.url,'http://localhost')
    if(url.searchParams.get('site_id')!==site||url.searchParams.get('requested_launch_id')!==launch){res.writeHead(409).end();return}
    if(req.method==='GET'){res.end(JSON.stringify({site_id:site,launch_id:launch,sessions:[session]}));return}
    if(req.method==='POST'&&url.pathname.endsWith('/1/sftp/upload')&&req.headers['x-netconsole-sftp-request']===requestId){
      const chunks=[];for await(const chunk of req)chunks.push(chunk)
      const payload=Buffer.concat(chunks);uploads.push(payload)
      res.end(JSON.stringify({site_id:site,launch_id:launch,status:'uploaded',remote_path:'/home/config.bin',size:payload.length,sha256:createHash('sha256').update(payload).digest('hex')}))
      return
    }
    res.writeHead(403).end()
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  try{
    const owned={baseUrl:'http://127.0.0.1:'+server.address().port,siteId:site,launchId:launch,token,runtimeTerminalEnabled:true,copyReadonly:false,
      async prepareRuntimeSftpUpload(handle,directory,name,length,digest){
        assert.deepEqual([handle,directory,name,length,digest],['1','/home','config.bin',data.length,createHash('sha256').update(data).digest('hex')])
        preparations++
        return {requestId,scope:{target:'/home/config.bin',session}}
      }}
    const args={owned,handle:'1',remoteDirectory:'/home',isCurrent:()=>true,choose:async()=>({canceled:false,filePaths:[local]})}
    assert.equal(await uploadNativeSftpFile({...args,confirm:async()=>false}),'cancelled')
    assert.equal(preparations,0);assert.equal(uploads.length,0)
    assert.equal(await uploadNativeSftpFile({...args,confirm:async(scope)=>{confirmations.push(scope);return true}}),'uploaded')
    assert.deepEqual(confirmations,[{localPath:local,remotePath:'/home/config.bin',address:'192.0.2.1',role:'BACKUP',bytes:data.length}])
    assert.deepEqual(uploads,[data]);assert.equal(preparations,1)
    assert.deepEqual(await readFile(local),data)
    assert.equal(await uploadNativeSftpFile({...args,confirm:async()=>{await writeFile(local,Buffer.from('different'));return true}}),'failed')
    assert.equal(uploads.length,1);assert.equal(preparations,1)
  }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await rm(root,{recursive:true})}
})
