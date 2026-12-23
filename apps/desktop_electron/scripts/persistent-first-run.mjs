// First-party fixed source/frozen child. Native Main owns choices and approval.
import { spawn } from 'node:child_process'
import { dirname } from 'node:path'
import { createInterface } from 'node:readline'
import { catalogChildInvocation, validateCatalogApproval } from './persistent-catalog-launch.mjs'

function localPath(value) {
  return typeof value==='string' && /^[A-Za-z]:\\/u.test(value) && value.length<=2048 && !value.includes('\0')
}

export async function runPersistentFirstImport(approval, {choosePackage,chooseName,chooseParent,confirm,spawnChild=spawn}) {
  const selected=validateCatalogApproval(approval)
  if (!('operatorDirectory' in selected)) return 'failed'
  if ((typeof choosePackage==='function')===(typeof chooseName==='function')) return 'failed'
  let request
  if (chooseName) {
    const displayName=await chooseName()
    if (!displayName) return 'cancelled'
    if (typeof displayName!=='string'||displayName!==displayName.trim()||displayName.length>255||/[\u0000-\u001f\u007f]/u.test(displayName)) return 'failed'
    request={command:'preview-first-empty',display_name:displayName}
  } else {
    const pkg=await choosePackage()
    if (pkg.canceled || !pkg.filePaths?.[0]) return 'cancelled'
    if (!localPath(pkg.filePaths[0])) return 'failed'
    request={command:'preview-first-import',package:pkg.filePaths[0]}
  }
  const parent=await chooseParent()
  if (parent.canceled || !parent.filePaths?.[0]) return 'cancelled'
  if (!localPath(parent.filePaths[0])) return 'failed'
  request.data_parent=parent.filePaths[0]
  const packaged='backendExecutable' in selected
  const executable=packaged?selected.backendExecutable:selected.pythonExecutable
  const {env}=catalogChildInvocation('product',process.env,packaged)
  const child=spawnChild(executable,packaged?['--v2-product-first-run']:['-B','-m','netconsole.backend.v2_product_first_run'],{
    cwd:packaged?dirname(executable):selected.backendSourceRoot,env,stdio:['pipe','pipe','ignore'],windowsHide:true,
  })
  const closed=new Promise(resolve=>child.once('close',(code,signal)=>resolve({code,signal})))
  child.once('error',()=>child.stdout.destroy())
  child.stdin.on('error',()=>undefined)
  const reader=createInterface({input:child.stdout,crlfDelay:Infinity})
  const iterator=reader[Symbol.asyncIterator]()
  const line=async()=>{
    const value=await iterator.next()
    if (value.done || value.value.length>8192) throw new Error('first-run protocol missing')
    return JSON.parse(value.value)
  }
  let confirmed=false
  try {
    child.stdin.write(JSON.stringify(request)+'\n')
    const offer=await line()
    const p=offer.preview
    if (offer.event!=='preview' || !/^[0-9a-f]{32}$/.test(offer.preview_id) || !p ||
      Object.keys(p).sort().join(',')!=='devices,display_name,installed_snapshot_sha256,organizations,site_id,source_snapshot_sha256,target' ||
      typeof p.display_name!=='string' || !p.display_name.trim() ||
      !(typeof p.site_id==='number' ? Number.isSafeInteger(p.site_id)&&p.site_id>0 : typeof p.site_id==='string'&&/^[1-9][0-9]{0,18}$/.test(p.site_id)&&BigInt(p.site_id)<=9223372036854775807n) ||
      !Number.isSafeInteger(p.devices)||p.devices<0||!Number.isSafeInteger(p.organizations)||p.organizations<1||
      (chooseName ? p.source_snapshot_sha256!==null||p.site_id!==1||p.devices!==0||p.organizations!==1||p.display_name!==request.display_name : !/^[0-9a-f]{64}$/.test(p.source_snapshot_sha256)) || !/^[0-9a-f]{64}$/.test(p.installed_snapshot_sha256)||
      !localPath(p.target) || p.target.toLowerCase()!==parent.filePaths[0].replace(/\\$/,'').toLowerCase()+'\\netconsoledata-v2') {
      child.stdin.end()
      return 'failed'
    }
    confirmed=await confirm(Object.freeze({...p}))
    child.stdin.end(JSON.stringify({command:confirmed?'confirm-first-import':'cancel-first-import',preview_id:offer.preview_id})+'\n')
    const final=await line()
    const exit=await closed
    if (exit.signal!==null || exit.code!==0) return confirmed?'unconfirmed':'failed'
    return final.event===(confirmed?'created':'cancelled')&&Object.keys(final).length===1
      ? confirmed?'created':'cancelled' : confirmed?'unconfirmed':'failed'
  } catch {
    child.stdin.end()
    // Never kill a potentially committing child. Its on-disk pending proof
    // must be reviewed after an uncertain result; no normal launcher retry.
    return confirmed?'unconfirmed':'failed'
  } finally {
    reader.close()
  }
}
