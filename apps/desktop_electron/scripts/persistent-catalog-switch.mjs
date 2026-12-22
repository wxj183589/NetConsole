/** Render only the exact protected selection and roster supplied by the owned child. */
export function bindCatalogWindowTitle(window, owned, surface) {
  const title = `NetConsole V2 · ${surface === 'product' ? '基础资料' : '只读目录'} · 局点 ${owned.siteId}`
  window.setTitle(title)
  window.on('page-title-updated', event => {
    event.preventDefault()
    window.setTitle(title)
  })
}

export function catalogSiteMenu(owned, selectSite) {
  return {
    label: '局点',
    submenu: owned.siteChoices.map(siteId => siteId === owned.siteId
      ? { label: `当前局点 ${siteId}`, enabled: false }
      : { label: `切换至局点 ${siteId}`, click: () => selectSite(siteId) }),
  }
}

/** Instructions only: neither the native menu nor a renderer may issue an intent. */
export function catalogQuickPingPreparationMenu(showNotice, packaged = false) {
  const command = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-quick-ping-prepare'
    : 'python -m netconsole.backend.v2_product_quick_ping_prepare'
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
          + '核对当前批准范围并键入 PREPARE。准备不会启动采集。',
      }),
    }],
  }
}

/** Preparing an identity is not a collector grant, and this menu only displays instructions. */
export function catalogNativeLaunchPreparationMenu(showNotice, packaged = false) {
  const command = packaged
    ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-native-launch-prepare --confirm-prepare'
    : 'python -m netconsole.backend.v2_product_native_launch_prepare --confirm-prepare'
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
          + '已有启动票据不会覆盖或自动删除；如已过期、已消费或状态不明，请按批准的人工恢复流程核查。',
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
          + '准备只把精确导出文件以 CREATE_NEW 方式放入已批准 inbox，不覆盖文件、不改真实 DATA、不启用或切换新局点。准备完成后重新打开产品，再使用“首次导入基础资料快照”。',
      }),
    }],
  }
}

/** A new window never opens before the previous child has proved clean closure. */
export async function runCatalogSiteWindows({ launch, present, isStopping, onCloseUnconfirmed }) {
  async function proveClose(close) {
    if (!onCloseUnconfirmed) return close()
    for (;;) {
      try { await close(); return } catch {
        // The operator can request another bounded observation. A failed
        // notice must not cause teardown or a new owner either.
        try { await onCloseUnconfirmed() } catch { await new Promise(() => {}) }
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
  for (;;) {
    if (isStopping()) return
    let owned
    try {
      owned = await launch(request)
    } catch (error) {
      if (!await proveFailedLaunch(error) || previous === undefined || isStopping()) throw error
      // Recovery uses a new independently approved prior site; never reuse a
      // stale process, endpoint, renderer or token.
      try { owned = await launch(previous) } catch (recoveryError) {
        await proveFailedLaunch(recoveryError)
        throw recoveryError
      }
    }
    let choice
    try {
      if (!isStopping()) choice = await present(owned)
    } finally {
      await proveClose(owned.close)
    }
    if (isStopping() || choice === undefined) return
    if (choice === owned.siteId || !owned.siteChoices.includes(choice)) {
      throw new Error('Unapproved Catalog switch')
    }
    previous = owned.siteId
    request = choice
  }
}
