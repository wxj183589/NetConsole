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
        detail: `关闭 V2 产品后，在${consoleLocation}运行：\n`
          + `${command} --inspect-intent\n`
          + `${command} --verify-intent\n`
          + `仅在 READY_FOR_EXPLICIT_PREPARE 后，才可另行明确确认：\n${command} --confirm-prepare\n`
          + '核对当前批准范围并键入 PREPARE。准备不会启动采集。',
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
