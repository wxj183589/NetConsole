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

/**
 * One window owns at most two independent ordinary runtime collection HTTPs.
 * Keep the private credential/prompt phase single-flight. Never infer native
 * exit from a rejected/unknown HTTP response; park that device until the
 * owning site's normal close/drain protocol proves release.
 */
export function createPersistentNativeCollectionScope(limit = 2) {
  if (!Number.isInteger(limit) || limit < 1) throw new Error('Invalid native collection concurrency')
  const active = new Map()
  const uncertain = new Set()
  let prompting
  return {
    busyForFile: () => active.size > 0 || uncertain.size > 0,
    reserve(deviceId) {
      if (prompting || active.has(deviceId) || uncertain.has(deviceId) || active.size + uncertain.size >= limit)
        throw new Error('已有设备采集或凭据操作正在执行')
      const ticket = { deviceId, pending: undefined, capturing: false }
      active.set(deviceId, ticket)
      prompting = ticket
      const owned = () => active.get(deviceId) === ticket
      return {
        attach(pending) {
          if (!owned()) throw new Error('Native collection admission lost')
          ticket.pending = pending
        },
        captureStarted() {
          if (!owned() || prompting !== ticket) throw new Error('Native collection prompt scope changed')
          ticket.capturing = true
          prompting = undefined
        },
        finish(status) {
          if (!owned()) return
          if (prompting === ticket) prompting = undefined
          active.delete(deviceId)
          if (status !== 'observed' && status !== 'raw_only' && (status !== 'failed' || ticket.capturing)) uncertain.add(deviceId)
        },
      }
    },
    async drainHttp() {
      await Promise.allSettled([...active.values()].map(ticket => ticket.pending))
    },
  }
}
