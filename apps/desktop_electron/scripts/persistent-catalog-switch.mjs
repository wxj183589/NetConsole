/** Verified labels are presentation only; opaque integers still own the native switch. */
export function catalogSiteLabel(owned,siteId){
  const label=owned.siteLabels?.[siteId]
  const choices=owned.siteChoices??[siteId]
  if(typeof label!=='string'||!label.trim()){
    return choices.length>1?`名称未核实（局点 ${choices.indexOf(siteId)+1}）`:'局点名称未核实'
  }
  const same=choices.filter(id=>owned.siteLabels?.[id]===label)
  return same.length>1?`${label}（同名 ${same.indexOf(siteId)+1}）`:label
}

export function bindCatalogWindowTitle(window, owned, surface) {
  const update=()=>window.setTitle(`NetConsole V2 · ${owned.copyReadonly ? '整站副本 · 只读' : surface === 'product' ? '基础资料' : '只读目录'} · ${catalogSiteLabel(owned,owned.siteId)}`)
  update()
  window.on('page-title-updated', event => {
    event.preventDefault()
    update()
  })
  const release=owned.onSiteLabelsChanged?.(update)
  if(release)window.once('closed',release)
}

export function catalogSiteMenu(owned, selectSite, reopenCurrent) {
  return {
    label: '局点',
    submenu: [...owned.siteChoices.map(siteId => siteId === owned.siteId
      ? { id:`site-choice-${siteId}`,label: `当前局点：${catalogSiteLabel(owned,siteId).replaceAll('&','&&')}`, enabled: false }
      : { id:`site-choice-${siteId}`,label: `切换至：${catalogSiteLabel(owned,siteId).replaceAll('&','&&')}`, click: () => selectSite(siteId) }),
      ...(owned.copyReadonly===false && reopenCurrent ? [{type:'separator'}, {id:'reopen-current-site',label:'重新打开当前局点（已停止采集）…',click:reopenCurrent}] : [])],
  }
}

/** Instructions only: neither the native menu nor a renderer may issue an intent. */
export function catalogQuickPingPreparationMenu(showNotice, packaged = false) {
  const command = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-quick-ping-prepare'
    : 'python -m netconsole.backend.v2_product_quick_ping_prepare'
  const completion = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-quick-ping-completion-stage'
    : 'python -m netconsole.backend.v2_product_quick_ping_completion_stage'
  const history = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-quick-ping-history-approve'
    : 'python -m netconsole.backend.v2_product_quick_ping_history_approve'
  const consoleLocation = packaged ? '安装目录中的 Windows 本地交互控制台' : '受信任的 Windows 源码发行版的本地交互控制台'
  return {
    label: 'Quick Ping',
    submenu: [{
      label: '独立批准与准备说明…',
      click: () => showNotice({
        type: 'info',
        title: 'Quick Ping 独立批准与准备',
        message: 'Quick Ping 必须先取得独立批准的准备意向。当前菜单不验证或授予权限。',
        detail: `关闭 V2 产品后，已授权操作员可在${consoleLocation}运行：\n`
          + `${command} --preview-intent\n${command} --stage-intent\n`
          + '预览仅只读；核对已有采集源、当前代次、未使用的准入 ID、设备/管理地址整数 ID、主备角色/IP 和 4–8 个 Raw 槽位，意向签发须明确键入 CONFIRM INTENT。不会创建采集任务或启动采集。\n'
          + `已有独立批准意向时不要重复签发；检查并验证：\n${command} --inspect-intent\n${command} --verify-intent\n`
          + `仅在 READY_FOR_EXPLICIT_PREPARE 后，才可另行明确确认：\n${command} --confirm-prepare\n`
          + '核对当前批准范围并键入 PREPARE。准备不会启动采集。\n'
          + `已有独立一次性启动身份及已批准但未派发的采集任务时，启动产品前准备完成证明槽位：\n${completion} --preview-completion\n${completion} --stage-completion\n`
          + '核对待执行任务与空 Raw 槽位后键入 STAGE COMPLETION；仅预留空完成证明，不启动采集，不授予历史读取权限。\n'
          + `已有完成证明的历史运行：\n${history} --preview-history\n${history} --stage-history\n`
          + '核对原运行及已保存事实后键入 STAGE HISTORY，仅准备独立读取授权。\n'
          + `${history} --confirm-history\n`
          + '明确键入 APPROVE HISTORY。不会启动采集或覆盖历史。',

      }),
    }],
  }
}

/** Preparing an identity is not a collector grant, and this menu only displays instructions. */
export function catalogNativeLaunchPreparationMenu(showNotice, packaged = false) {
  const command = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-native-launch-prepare --confirm-prepare'
    : 'python -m netconsole.backend.v2_product_native_launch_prepare --confirm-prepare'
  const heartbeat = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-heartbeat-prepare'
    : 'python -m netconsole.backend.v2_product_heartbeat_prepare'
  const heartbeatHistory = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-heartbeat-history-prepare'
    : 'python -m netconsole.backend.v2_product_heartbeat_history_prepare'
  const mrMesh = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-mr-mesh-prepare'
    : 'python -m netconsole.backend.v2_product_mr_mesh_prepare'
  const acMesh = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-ac-mesh-prepare'
    : 'python -m netconsole.backend.v2_product_ac_mesh_prepare'
  const consoleLocation = packaged ? '安装目录中的 Windows 本地交互控制台' : '受信任的 Windows 源码发行版的本地交互控制台'
  return {
    label: '原生启动',
    submenu: [{
      label: '一次性启动身份准备说明…',
      click: () => showNotice({
        type: 'info',
        title: 'Heartbeat / Syslog 原生启动身份准备',
        message: '仅准备一次性启动身份，不签发任何采集授权；当前菜单不会执行命令或启动采集。',
        detail: `正常关闭 V2 产品并确认后端排空后，在${consoleLocation}运行：\n`
          + `${command}\n`
          + '核对控制台显示的已登记局点、新启动 ID 和 15 分钟有效期，并明确键入 PREPARE。\n'
          + '随后仍须独立操作员提供与该启动 ID 匹配的业务采集授权。重新打开产品不会自动采集。\n'
          + '已有启动票据不会覆盖或自动删除；如已过期、已消费或状态不明，请按批准的人工恢复流程核查。\n'
          + `Heartbeat 首次准备独立证据目录（键入 CREATE EVIDENCE）：\n${heartbeat} --prepare-evidence\n`
          + `获得一次性启动身份且已有核实采集源后：\n${heartbeat} --preview-run\n${heartbeat} --confirm-run\n`
          + '核对设备、管理地址整数 ID、主备角色/IP、采样数量及时间窗口后明确键入 APPROVE HEARTBEAT。不会自动开始采集。\n'
          + `已有真实完成证明的历史运行，且当前读取启动身份另行准备后：\n${heartbeatHistory} --preview-history\n${heartbeatHistory} --confirm-history\n`
          + '核对原始运行、已封存槽及原始身份，明确键入 APPROVE HISTORY。不会启动采集或覆盖历史。\n'
          + `MR Mesh-Link 已登记采集源与一次性启动身份后：\n${mrMesh} --preview-run\n${mrMesh} --confirm-run\n`
          + `AC Mesh-Link 独立批准：\n${acMesh} --preview-run\n${acMesh} --confirm-run\n`
          + '核对 AC 与来源身份，键入 APPROVE AC MESH；不会启动采集。\n'
          + '核对原生 MR、管理地址与来源身份，键入 APPROVE MR。任务和会话 ID 由 Tasks 分配，重新打开产品后才可提供独立一次性 SSH 凭据。菜单不创建授权或自动采集。\n'
          + `MR 已确认正常退出、原始授权与关闭证明仍存在时，仅补投影原有 Raw：\n${mrMesh} --preview-recovery\n${mrMesh} --confirm-recovery\n`
          + '核对任务、会话和已验证记录后键入 PROJECT MR；不连接设备，不重新采集。',
      }),
    }],
  }
}

/** First-source registration requires independent enrolled scope and a native operator, not the menu. */
export function catalogCollectorSourcePreparationMenu(showNotice, packaged = false) {
  const command = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-collector-source-prepare'
    : 'python -m netconsole.backend.v2_product_collector_source_prepare'
  const consoleLocation = packaged ? '安装目录中的 Windows 本地交互控制台' : '受信任的 Windows 源码发行版的本地交互控制台'
  return {
    label: '采集源',
    submenu: [{
      label: '首次采集源登记说明…',
      click: () => showNotice({
        type: 'info',
        title: 'V2 首次采集源登记',
        message: '仅用于已批准且尚无采集源和设备映射的主局点。菜单不登记采集源、不签发授权，也不会自动采集。',
        detail: `正常关闭 V2 产品并确认后端排空后，在${consoleLocation}运行：\n`
          + `${command} --confirm-register --source-name "SOURCE_NAME" --device-id DEVICE_ID --local-device-id LOCAL_DEVICE_ID\n`
          + '将三个大写占位符分别替换为已核实且独立批准的采集源名称、现有设备整数 ID 和源本地设备整数 ID，不能猜测或临时生成设备身份。\n'
          + '核对控制台显示的受信任局点及映射，明确键入 REGISTER。新增采集源并不授予采集权限；已有映射不覆盖。',
      }),
    }],
  }
}

/** The native menu describes the fixed local operator workflow only. */
export function catalogSyslogPreparationMenu(showNotice, packaged = false) {
  const prefix = packaged ? '.\\resources\\backend\\NetConsoleBackend.exe' : 'python -m'
  const prepare = packaged ? `${prefix} --v2-syslog-prepare` : `${prefix} netconsole.backend.v2_product_syslog_prepare`
  const settings = packaged ? `${prefix} --v2-syslog-settings-prepare` : `${prefix} netconsole.backend.v2_product_syslog_settings_prepare`
  const projection = packaged ? `${prefix} --v2-syslog-projection` : `${prefix} netconsole.backend.v2_product_syslog_projection`
  return {
    label: 'Syslog',
    submenu: [{
      label: '采集准备与历史发布说明…',
      click: () => showNotice({
        type: 'info',
        title: 'Syslog 原生采集与历史 Facts',
        message: '仅提供已授权操作员的本地交互命令，不执行命令、不自动授予权限、不启动采集。',
        detail: '正常关闭产品并确认后端排空后，在 Windows 本地交互控制台执行。\n'
          + `修改已保存配置（使用实际所需的地址与端口，协议标志 0/1，至少开启一种）：\n${settings} --confirm-save --address 0.0.0.0 --port 514 --tcp-enabled 1 --udp-enabled 1\n`
          + '核对旧值与拟保存值后明确键入 SAVE。保存不会启动监听，旧授权不会被覆盖。\n'
          + `首次准备独立证据目录（键入 CREATE EVIDENCE）：\n${prepare} --prepare-evidence\n`
          + '先使用“原生启动”菜单说明准备一次性启动身份；确认已有保存的监听配置及未使用的整数 ID。\n'
          + `${prepare} --preview-run\n${prepare} --confirm-run\n`
          + '核对同一监听地址及端口、TCP/UDP 开关与作用域，明确键入 APPROVE SYSLOG。准备本身不会监听。\n'
          + '已停止并封段后，使用实际原始启动 ID 与段号，不可猜测：\n'
          + `${projection} --preview-projection CAPTURE_LAUNCH SEGMENT\n${projection} --prepare-projection CAPTURE_LAUNCH SEGMENT\n`
          + '核对实际封段与记录范围后键入 PREPARE SYSLOG，随后独立确认发布：\n'
          + `${projection} --confirm-projection\n`
          + '键入 PROJECT SYSLOG。既有授权、目录与原始证据不会自动覆盖。',
      }),
    }],
  }
}

/** Static import preparation is a native operator action, never a renderer action. */
export function catalogStaticImportPreparationMenu(showNotice, packaged = false) {
  const command = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-static-import-prepare --confirm-prepare'
    : 'python -m netconsole.backend.v2_static_catalog_import_prepare --confirm-prepare'
  const consoleLocation = packaged ? '安装目录中的 Windows 本地交互控制台' : '受信任的 Windows 源码发行版的本地交互控制台'
  return {
    label: 'Static 导入',
    submenu: [{
      label: '准备已导出的基础资料快照…',
      click: () => showNotice({
        type: 'info',
        title: 'Static 基础资料导入准备',
        message: '当前菜单不读取文件、不创建授权，也不修改 DATA；准备必须由本地操作员执行。',
        detail: `正常关闭 V2 产品并确认后端排空后，在${consoleLocation}运行：\n`
          + `${command}\n`
          + '只输入已批准导出的完整文件名。命令会复核固定主局点、现有 catalog-static-import approval、目标新局点、approved export 目录、inbox 原生身份和快照 SHA-256；随后明确键入 PREPARE。\n'
          + '准备只把精确导出文件以 CREATE_NEW 方式放入已批准 inbox，不覆盖文件、不改真实 DATA、不启用或切换新局点。准备完成后重新打开产品，再使用“导入 V2 轻量包（Static）”。',
      }),
    }],
  }
}

/** The native file menu can request return only from the current owned copy. */
export async function requestReturnFromStoppedCopy({ owned, canReturnToSource, isCurrent, confirm }) {
  if (owned.copyReadonly !== true || canReturnToSource !== true || !isCurrent()) return undefined
  if (await confirm() !== true || !isCurrent()) return undefined
  return 'return-to-source'
}

/** Only a proven stopped owned native product may request a fresh same-site launch.
 * The actual Child close below remains an independent mandatory gate. */
const approvedStoppedReopens = new WeakSet()
export async function requestReopenStoppedCatalog({owned,isCurrent,confirm}) {
  approvedStoppedReopens.delete(owned)
  const eligible=()=>owned.copyReadonly===false && owned.siteChoices.includes(owned.siteId) && isCurrent()
  async function stopped() {
    if(!eligible() || !/^http:\/\/127\.0\.0\.1:[1-9][0-9]*$/u.test(owned.baseUrl)) return false
    const query=new URLSearchParams({site_id:owned.siteId,launch_id:owned.launchId})
    const response=await fetch(owned.baseUrl+'/api/v2/integer/unattended/status?'+query,{
      headers:{'x-netconsole-session':owned.token},redirect:'error',cache:'no-store',signal:AbortSignal.timeout(5000),
    })
    if(!response.ok)return false
    const status=await response.json()
    const owners=['quick_ping','heartbeat','syslog','fit_ap_optical','switch_lldp','switch_port_inventory','ac_fit_ap_resources','mr_mesh_link','ac_mesh_link','config_snapshot','device_diagnostic']
    return eligible() && status?.model==='netconsole-v2-integer' && status.schema_version===1
      && String(status.site_id)===owned.siteId && status.launch_id===owned.launchId
      && status.state==='DRAINED' && status.terminal_for_launch===true && status.aggregate_start_available===false
      && status.aggregate_request_pending!==true && status.cycle?.active!==true && status.heartbeat_batch?.active!==true
      && !!status.owners && owners.every(key=>Object.hasOwn(status.owners,key))
      && Object.values(status.owners).every(owner=>owner?.configured===true
        ? owner.drain==='DRAINED' : owner?.configured===false && owner.drain==='NOT_CONFIGURED')
  }
  try {
    if(!await stopped() || await confirm()!==true || !await stopped()) return undefined
    approvedStoppedReopens.add(owned)
    return 'reopen-current-site'
  } catch { return undefined }
}

/** A new window requires the prior child to close or a verified interrupted-writer exit. */
export async function runCatalogSiteWindows({ launch, present, isStopping, onCloseUnconfirmed, onReturnUnavailable }) {
  async function proveClose(close, copyReadonly = false, recoveringWriter = false) {
    for (;;) {
      try { await close(); return } catch (error) {
        if (recoveringWriter && error?.childExited === true) return
        if (!onCloseUnconfirmed) throw error
        if (error?.childExited === true) {
          try { await onCloseUnconfirmed({ copyReadonly, terminal: true }) } catch { /* already exited */ }
          throw error
        }
        // The operator can request another bounded observation. A failed
        // notice must not cause teardown or a new owner either.
        try { await onCloseUnconfirmed(copyReadonly ? { copyReadonly: true, terminal: false } : undefined) }
        catch {
          // If the shell cannot show a notice, keep observing this same child.
          // Back off even when both close and the notice reject immediately.
          await new Promise(resolve => setTimeout(resolve, 250))
        }
      }
    }
  }
  async function proveFailedLaunch(error) {
    if (error?.childClosed === true) return true
    if (typeof error?.retryClose !== 'function' || !onCloseUnconfirmed) return false
    // A failed, unpresented candidate may only be retired after observed
    // process exit. No renderer token was given out during its launch.
    await proveClose(error.retryClose)
    return true
  }
  let request
  let previous
  // A return is tied to the original actually owned local session from
  // which the copy menu was invoked, never the copied site's integer ID.
  let copyOrigin
  let returnOriginBinding
  let copyReaderSelection
  let configRestartSite
  let sameSiteRestart
  let writerRestartUsed = false
  for (;;) {
    if (isStopping()) return
    let owned
    try {
      owned = await launch(request, returnOriginBinding !== undefined ? { returnOriginBinding } : copyReaderSelection===undefined?undefined:{copyReaderSelection})
    } catch (error) {
      const retired = await proveFailedLaunch(error)
      if (returnOriginBinding !== undefined) {
        // Do not reinterpret a copy's own integer ID as a local site or
        // silently reopen the copy after a failed return.
        if (retired && !isStopping()) await onReturnUnavailable?.()
        throw error
      }
      if (!retired || previous === undefined || isStopping()) throw error
      // Recovery uses a new independently approved prior site; never reuse a
      // stale process, endpoint, renderer or token.
      const origin = copyOrigin
      copyOrigin = undefined
      try {
        owned = await launch(previous, origin === undefined ? undefined : { returnOriginBinding: origin.binding })
      } catch (recoveryError) {
        const retiredRecovery = await proveFailedLaunch(recoveryError)
        if (origin !== undefined && retiredRecovery && !isStopping()) await onReturnUnavailable?.()
        throw recoveryError
      }
    }
    returnOriginBinding = undefined
    copyReaderSelection = undefined
    if(sameSiteRestart!==undefined){
      if(owned.siteId!==sameSiteRestart.siteId || owned.copyReadonly!==false || !owned.launchId || !owned.token
        || owned.launchId===sameSiteRestart.launchId || owned.token===sameSiteRestart.token){
        await proveClose(owned.close,owned.copyReadonly===true)
        throw new Error('Fresh same-site owned launch unconfirmed')
      }
      sameSiteRestart=undefined
    }
    if (configRestartSite !== undefined) {
      if (owned.siteId !== configRestartSite || owned.copyReadonly || !owned.runtimeCollectionOperations?.includes('config-snapshot')) {
        await proveClose(owned.close,owned.copyReadonly===true)
        throw new Error('Configuration schema upgrade cold product capability unconfirmed')
      }
      configRestartSite=undefined
    }
    const canReturnToSource = owned.copyReadonly === true && copyOrigin !== undefined
    let choice
    let recoveringWriter = false
    let stopWriterObservation
    try {
      if (!isStopping()) {
        if (writerRestartUsed) stopWriterObservation = owned.observeStablePrimaryWriter?.(() => { writerRestartUsed = false })
        choice = await present(owned, canReturnToSource ? { canReturnToSource: true } : undefined)
      }
    } finally {
      stopWriterObservation?.()
      recoveringWriter = choice === 'recover-interrupted-site' && !writerRestartUsed && !isStopping()
        && owned.copyReadonly === false && owned.siteChoices.includes(owned.siteId)
        && !!owned.launchId && !!owned.token && owned.interruptedWriterExited?.() === true
      await proveClose(owned.close, owned.copyReadonly === true, recoveringWriter)
    }
    if (isStopping() || choice === undefined) return
    if (choice === 'recover-interrupted-site') {
      if (!recoveringWriter) throw new Error('Interrupted Catalog writer restart unconfirmed')
      writerRestartUsed = true
      sameSiteRestart = { siteId: owned.siteId, launchId: owned.launchId, token: owned.token }
      request = owned.siteId
      previous = undefined
      copyOrigin = undefined
      continue
    }
    if(choice==='reopen-current-site'){
      if(!approvedStoppedReopens.delete(owned) || owned.copyReadonly!==false || !owned.siteChoices.includes(owned.siteId) || !owned.launchId || !owned.token)
        throw new Error('Unapproved Catalog reopen')
      sameSiteRestart={siteId:owned.siteId,launchId:owned.launchId,token:owned.token}
      request=owned.siteId
      previous=undefined
      copyOrigin=undefined
      continue
    }
    if (choice === 'restart-config-schema') {
      if (owned.copyReadonly || owned.configSchemaUpgradeConfirmed!==true) throw new Error('Unconfirmed configuration schema upgrade restart')
      configRestartSite=owned.siteId
      request=owned.siteId
      previous=undefined
      copyOrigin=undefined
      continue
    }
    if (choice === 'return-to-source') {
      if (!canReturnToSource) throw new Error('Unapproved Catalog switch')
      previous = undefined
      request = copyOrigin.siteId
      returnOriginBinding = copyOrigin.binding
      copyOrigin = undefined
      continue
    }
    const isApprovedCopy = owned.copyReadonly === false
      && typeof owned.copyReaderScope?.digest === 'string'
      && /^[0-9a-f]{64}$/u.test(owned.copyReaderScope.digest)
      && typeof owned.copyReaderScope.originBinding === 'string'
      && /^[0-9a-f]{64}$/u.test(owned.copyReaderScope.originBinding)
      && choice === 'copy:' + owned.copyReaderScope.digest
    if (!isApprovedCopy && (typeof choice !== 'string' || choice.startsWith('copy:') || choice === owned.siteId || !owned.siteChoices.includes(choice))) {
      throw new Error('Unapproved Catalog switch')
    }
    copyOrigin = isApprovedCopy ? { siteId: owned.siteId, binding: owned.copyReaderScope.originBinding } : undefined
    copyReaderSelection=isApprovedCopy ? owned.copyReaderScope.selection : undefined
    previous = owned.siteId
    request = choice
  }
}
