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

export async function finishPersistentNativeCollection(admission, pending, reportUnconfirmed) {
  let status = 'unconfirmed'
  try {
    const result = await pending
    status = result.status
    return result
  } catch (cause) {
    if (reportUnconfirmed) return { status }
    throw cause
  } finally {
    admission.finish(status)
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
  const uncertain = new Map()
  const validContext = context => context && typeof context.operation === "string" && typeof context.addressId === "string"
    && context.operation.length > 0 && /^[1-9][0-9]{0,18}$/.test(context.addressId)
    && (context.radio === undefined || [1, 2, 3].includes(context.radio))
  let prompting
  return {
    busyForFile: () => active.size > 0 || uncertain.size > 0,
    reserve(deviceId, context) {
      if (context !== undefined && !validContext(context)) throw new Error("Invalid native recovery scope")
      if (prompting || active.has(deviceId) || uncertain.has(deviceId) || active.size + uncertain.size >= limit)
        throw new Error('已有设备采集或凭据操作正在执行')
      const ticket = { deviceId, context: context === undefined ? undefined : Object.freeze({operation:context.operation,addressId:context.addressId,radio:context.radio}), pending: undefined, capturing: false, recovering: undefined, proveExit: undefined }
      active.set(deviceId, ticket)
      prompting = ticket
      const owned = () => active.get(deviceId) === ticket
      return {
        attach(pending) {
          if (!owned()) throw new Error('Native collection admission lost')
          ticket.pending = pending
        },
        bindPreparedRecovery(proveExit) {
          if (!owned() || prompting !== ticket || ticket.capturing || typeof proveExit !== 'function' || ticket.proveExit !== undefined)
            throw new Error('Native prepared recovery scope changed')
          // Keep the preparation fence until actual capture or terminal
          // outcome. Merely holding a private token does not start capture.
          ticket.proveExit = proveExit
        },
        captureStarted(proveExit) {
          if (!owned() || prompting !== ticket || (proveExit !== undefined && typeof proveExit !== 'function'))
            throw new Error('Native collection prompt scope changed')
          if (proveExit !== undefined && ticket.proveExit !== undefined && ticket.proveExit !== proveExit)
            throw new Error("Native recovery token already bound")
          ticket.capturing = true
          // Only the original prepared private action can carry the
          // exact request-token-bound backend recovery callback.
          if (proveExit !== undefined) ticket.proveExit = proveExit
          prompting = undefined
        },
        finish(status, exactDrainConfirmed = false) {
          if (!owned()) return
          if (prompting === ticket) prompting = undefined
          active.delete(deviceId)
          if (!(exactDrainConfirmed === true && ['cancelled','failed','not_submitted'].includes(status))
              && status !== 'observed' && status !== 'raw_only' && (status !== 'failed' || ticket.capturing)) uncertain.set(deviceId,ticket)
        },
      }
    },
    async recover(deviceId, context) {
      const ticket = uncertain.get(deviceId)
      if (prompting || !ticket || ticket.recovering || !validContext(context)
        || !ticket.context || ticket.context.operation !== context.operation || ticket.context.addressId !== context.addressId || ticket.context.radio !== context.radio
        || typeof ticket.proveExit !== 'function') return false
      const pending = Promise.resolve().then(ticket.proveExit)
      ticket.recovering = pending
      try {
        const confirmed = await pending
        if (confirmed !== true || uncertain.get(deviceId) !== ticket) return false
        uncertain.delete(deviceId)
        return true
      } catch { return false }
      finally { ticket.recovering = undefined }
    },
    async drainHttp() {
      await Promise.allSettled([...active.values()].map(ticket => ticket.pending)
        .concat([...uncertain.values()].map(ticket => ticket.recovering)))
    },
  }
}
