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

/** A new window never opens before the previous child has proved clean closure. */
export async function runCatalogSiteWindows({ launch, present, isStopping }) {
  let request
  let previous
  for (;;) {
    if (isStopping()) return
    let owned
    try {
      owned = await launch(request)
    } catch (error) {
      if (error?.childClosed !== true || previous === undefined || isStopping()) throw error
      // Recovery uses a new independently approved prior site; never reuse a
      // stale process, endpoint, renderer or token.
      owned = await launch(previous)
    }
    let choice
    try {
      if (!isStopping()) choice = await present(owned)
    } finally {
      await owned.close()
    }
    if (isStopping() || choice === undefined) return
    if (choice === owned.siteId || !owned.siteChoices.includes(choice)) {
      throw new Error('Unapproved Catalog switch')
    }
    previous = owned.siteId
    request = choice
  }
}
