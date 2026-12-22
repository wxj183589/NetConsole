/** Bind one exact initial document, then allow only its own SPA history updates. */
export function createPersistentShellScope(window, target, isTrusted) {
  let boundFrame
  const allowed = event => Boolean(
    !window.isDestroyed() && isTrusted(event)
    && boundFrame && event.senderFrame === boundFrame
    && window.webContents.mainFrame === boundFrame,
  )
  return {
    bindRuntime(event) {
      if (window.isDestroyed() || !isTrusted(event)) return false
      if (!boundFrame) {
        if (event.senderFrame?.url !== target) return false
        boundFrame = event.senderFrame
      }
      return allowed(event)
    },
    allowed,
  }
}
