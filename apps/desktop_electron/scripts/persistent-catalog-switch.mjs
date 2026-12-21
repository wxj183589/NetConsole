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
