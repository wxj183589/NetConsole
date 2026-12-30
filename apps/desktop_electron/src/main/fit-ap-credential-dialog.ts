import { BrowserWindow, ipcMain } from 'electron'
import { randomBytes } from 'node:crypto'
import { join } from 'node:path'
import {
  isTrustedFitApPromptSender, type AcResourceCredentialScope, type FitApCredentials,
  type FitApCredentialScope, type SwitchCredentialScope, type NativeTerminalCredentialScope, type LocalSshCredentialScope,
} from '../../scripts/persistent-catalog-launch.mjs'
import { secureWebPreferences } from './security'

const channel = 'netconsole:v2-fit-ap:credential'
type NativeCredentialOperation = 'fit-ap' | 'switch-lldp' | 'switch-port-inventory' | 'ac-fit-ap-resources' | 'mr-mesh-link' | 'mr-mesh-switch-history' | 'mr-channel-busy' | 'mr-radio-statistics' | 'ac-mesh-link' | 'config-snapshot' | 'device-diagnostic'

export async function promptFitApCredential(
  parent: BrowserWindow, scope: FitApCredentialScope | SwitchCredentialScope | AcResourceCredentialScope | NativeTerminalCredentialScope | LocalSshCredentialScope, isCurrent: () => boolean,
  provide: (credentials: FitApCredentials) => Promise<'accepted' | 'failed' | 'unconfirmed'>,
  operation?: NativeCredentialOperation,
  radio?: 1 | 2 | 3,
): Promise<'accepted' | 'failed' | 'unconfirmed' | 'cancelled'> {
  if (!isCurrent()) return 'cancelled'
  // Values are fixed child-announced decimal IDs, ASCII IP and role. Do not
  // embed any credential in HTML, URL, argv, files or a product page.
  const local = 'scope_key' in scope
  const terminal = 'protocol' in scope
  const protocol = terminal ? scope.protocol : 'SSH'
  const isSwitchPortInventory = operation === 'switch-port-inventory'
  const isSwitch = 'device_id' in scope
  const isAcResource = !isSwitch && !('fit_ap_id' in scope)
  const isMrSwitchHistory = operation === 'mr-mesh-switch-history'
  const isMrMesh = operation === 'mr-mesh-link' || isMrSwitchHistory || operation === 'mr-channel-busy' || operation === 'mr-radio-statistics'
  const isAcMesh = operation === 'ac-mesh-link'
  const config = operation === 'config-snapshot'
  const diagnostic = operation === 'device-diagnostic'
  const name = diagnostic ? '设备诊断' : config ? '配置采集' : local ? '设备连接设置' : terminal ? '设备控制台' : isAcMesh ? 'AC Mesh-Link' : isMrSwitchHistory ? 'MR 主链路切换记录' : operation === 'mr-channel-busy' ? 'MR Channel Busy' : operation === 'mr-radio-statistics' ? 'MR 射频统计' : isMrMesh ? 'MR Mesh-Link' : isSwitchPortInventory ? '交换机端口' : isSwitch ? '交换机 LLDP' : isAcResource ? 'AC/FIT-AP 资源' : 'FIT-AP 光衰'
  const identity = local ? '' : terminal ? ('主备地址：'+(scope.role==='PRIMARY'?'主用':'备用')) : isSwitch ? `${isAcMesh ? 'AC' : isMrMesh ? 'MR' : '交换机'} ${scope.device_id}`
    : isAcResource ? `AC ${scope.ac_id}`
      : `AC ${scope.ac_id} · AP ${'fit_ap_id' in scope ? scope.fit_ap_id : '未知'}`
  const detail = diagnostic ? `<p>目标 ${scope.address} · ${scope.role === "PRIMARY" ? "主管理地址" : "备用管理地址"}</p><p>使用已注册的只读诊断命令；诊断输出保存在 V2 Raw。凭据仅用于本次采集。</p>` : config ? `<p>目标 ${scope.address} · ${scope.role === "PRIMARY" ? "主管理地址" : "备用管理地址"}</p><p>仅获取当前配置与已保存配置，不写设备。凭据仅用于本次采集。</p>` : local ? `<p>目标 ${scope.address} · ${scope.role === "PRIMARY" ? "主管理地址" : "备用管理地址"}</p>
<p>凭据由 Windows 本机账户加密保存，不随轻量包传输。此操作不会启动采集。</p>` : terminal ? `<p>目标 ${scope.address} · ${identity}</p><p>凭据仅在本次连接中使用，不保存。取消请关闭窗口。</p>`
    : `<p>局点 ${scope.site_id} · ${identity} · 地址 ${scope.address_id} (${scope.role})</p>
<p>目标 ${scope.address}${radio === undefined ? '' : ' · Radio ' + radio} · 来源 ${scope.source_id} · 代次 ${scope.generation_id}</p>
<p>凭据不保存；此操作不会启动采集。取消请关闭窗口。</p>`
  const html = `<!doctype html><html lang="zh"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; form-action 'none'; base-uri 'none'">
<title>${name} ${protocol} 凭据</title>
<h3>${local ? '配置此管理地址的 SSH 凭据' : terminal ? "连接当前选定设备" : config ? "读取设备配置" : diagnostic ? "采集设备诊断信息" : `仅为已批准的 ${name} 任务提供一次凭据`}</h3>
${detail}
<form id="credential" autocomplete="off">
<label>${protocol} 端口 <input id="port" type="number" min="1" max="65535" value="${protocol==='TELNET'?23:22}" required></label><br>
<label>用户名 <input id="username" maxlength="255" autocomplete="off" ${terminal && protocol==='TELNET'?'':'required'}></label><br>
<label>密码 <input id="password" type="password" maxlength="1024" autocomplete="off" required></label><br>
<button type="submit">${local ? "保存配置" : terminal ? "连接" : "提供一次凭据"}</button></form></html>`
  const url = 'data:text/html;charset=utf-8,' + encodeURIComponent(html)
  const modal = new BrowserWindow({
    parent, modal: true, show: false, width: 560, height: 360, resizable: false,
    title: name + ' ' + protocol + ' 凭据',
    webPreferences: {
      ...secureWebPreferences(join(__dirname, '../preload/fit-ap-credential.cjs'), false),
      partition: 'v2-fit-ap-credential-' + randomBytes(16).toString('hex'),
    },
  })
  const session = modal.webContents.session
  modal.setMenu(null)
  modal.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  modal.webContents.on('will-navigate', event => event.preventDefault())
  modal.webContents.on('will-redirect', event => event.preventDefault())
  modal.webContents.on('will-attach-webview', event => event.preventDefault())
  session.on('will-download', event => event.preventDefault())
  session.setPermissionCheckHandler(() => false)
  session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false))
  let submitted = false
  let outcome: 'accepted' | 'failed' | 'unconfirmed' | 'cancelled' = 'cancelled'
  let pending: Promise<void> | undefined
  const closed = new Promise<void>(resolve => modal.once('closed', resolve))
  const closeModal = () => { if (!modal.isDestroyed()) modal.destroy() }
  parent.once('closed', closeModal)
  ipcMain.handle(channel, (event, credentials: FitApCredentials) => {
    if (submitted || !isCurrent() || !isTrustedFitApPromptSender(event, modal, url)) {
      throw new Error('Untrusted private FIT-AP credential prompt')
    }
    submitted = true
    pending = (async () => {
      try { outcome = await provide(credentials) }
      catch { outcome = 'failed' }
      finally { closeModal() }
    })()
    return undefined
  })
  try {
    await modal.loadURL(url)
    if (isCurrent() && !modal.isDestroyed()) modal.show()
    else closeModal()
    await closed
    await pending
    return isCurrent() ? outcome : 'cancelled'
  } finally {
    ipcMain.removeHandler(channel)
    parent.removeListener('closed', closeModal)
    closeModal()
    await session.clearStorageData()
    await session.closeAllConnections()
  }
}
