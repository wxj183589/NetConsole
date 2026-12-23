import { BrowserWindow, ipcMain } from 'electron'
import { randomBytes } from 'node:crypto'
import { join } from 'node:path'
import { isTrustedFitApPromptSender } from '../../scripts/persistent-catalog-launch.mjs'
import { secureWebPreferences } from './security'

const channel='netconsole:v2-first-site:name'

/** Same script-free isolated dialog/preload pattern as native credential prompts. */
export async function promptFirstSiteName():Promise<string|undefined>{
  const url='data:text/html;charset=utf-8,'+encodeURIComponent(`<!doctype html><html lang="zh"><meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; form-action 'none'; base-uri 'none'">
  <title>新建第一个 V2 局点</title><h3>新建第一个 V2 局点</h3>
  <p>请输入实际项目或线路名称。系统将自动分配局点编号。</p>
  <form id="first-site-name" autocomplete="off"><label>局点名称 <input id="site-name" maxlength="255" required autofocus></label>
  <button type="submit">继续</button></form><p>取消请直接关闭窗口。</p></html>`)
  const window=new BrowserWindow({width:500,height:260,resizable:false,show:false,title:'新建 V2 局点',
    webPreferences:{...secureWebPreferences(join(__dirname,'../preload/fit-ap-credential.cjs'),false),
      partition:'v2-first-site-name-'+randomBytes(16).toString('hex')}})
  const session=window.webContents.session
  window.setMenu(null)
  window.webContents.setWindowOpenHandler(()=>({action:'deny'}))
  window.webContents.on('will-navigate',event=>event.preventDefault())
  window.webContents.on('will-redirect',event=>event.preventDefault())
  window.webContents.on('will-attach-webview',event=>event.preventDefault())
  session.on('will-download',event=>event.preventDefault())
  session.setPermissionCheckHandler(()=>false)
  session.setPermissionRequestHandler((_contents,_permission,callback)=>callback(false))
  let name:string|undefined
  const closed=new Promise<void>(resolve=>window.once('closed',resolve))
  ipcMain.handle(channel,(event,value:unknown)=>{
    if (name!==undefined||!isTrustedFitApPromptSender(event,window,url)||typeof value!=='string'||
        !value.length||value.length>255||value!==value.trim()||/[\u0000-\u001f\u007f]/u.test(value))
      throw new Error('Untrusted first site name')
    name=value
    if (!window.isDestroyed()) window.destroy()
  })
  try {
    await window.loadURL(url)
    if (!window.isDestroyed()) window.show()
    await closed
    return name
  } finally {
    ipcMain.removeHandler(channel)
    if (!window.isDestroyed()) window.destroy()
    await session.clearStorageData()
    await session.closeAllConnections()
  }
}
